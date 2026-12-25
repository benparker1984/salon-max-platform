import SwiftUI
import AVFoundation

/// Reads salon links on device. No camera images are saved or uploaded.
struct SalonQRScanner: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var permitted = AVCaptureDevice.authorizationStatus(for: .video) == .authorized
    @State private var message = "Point your camera at the QR code supplied by your salon."
    @State private var showSettings = false
    var tenant: String? = nil
    let onScan: (URL) -> Void

    var body: some View {
        NavigationStack {
            VStack(spacing: 20) {
                Text(message).multilineTextAlignment(.center).padding(.horizontal)
                    .accessibilityAddTraits(.updatesFrequently)
                if permitted {
                    SalonCamera(active: scenePhase == .active, onCode: { value in
                        guard let url = SalonScope.scannedURL(value, tenant: tenant) else {
                            message = "Scan a salon setup or staff linking QR code from your own salon. Personal account cards and codes from another salon cannot link your account."
                            return false
                        }
                        onScan(url)
                        dismiss()
                        return true
                    }, onFailure: {
                        message = "The camera is unavailable. Close this screen and try again, or ask staff for help."
                        permitted = false
                    })
                    .accessibilityLabel("Salon QR code camera")
                    .clipShape(RoundedRectangle(cornerRadius: 16))
                    .padding(.horizontal)
                } else {
                    Image(systemName: "qrcode.viewfinder").font(.system(size: 64))
                    if showSettings {
                        Button("Open camera settings") {
                            if let url = URL(string: UIApplication.openSettingsURLString) {
                                UIApplication.shared.open(url)
                            }
                        }
                    }
                    Spacer()
                }
                Text("Reception QR codes connect your salon. Personal linking QR codes are shown privately by staff.")
                    .font(.footnote).multilineTextAlignment(.center).padding()
            }
            .padding(.top)
            .navigationTitle("Scan QR code")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
            .task { await checkPermission() }
            .onChange(of: scenePhase) { phase in
                if phase == .active { Task { await checkPermission() } }
            }
        }
    }

    @MainActor private func checkPermission() async {
        let status = AVCaptureDevice.authorizationStatus(for: .video)
        if status == .notDetermined {
            permitted = await AVCaptureDevice.requestAccess(for: .video)
        } else { permitted = status == .authorized }
        showSettings = !permitted
        if !permitted {
            message = "Camera access is needed to scan your salon's QR code. Allow access in Settings, or enter your salon code manually."
        } else { message = "Point your camera at the QR code supplied by your salon." }
    }
}

private struct SalonCamera: UIViewControllerRepresentable {
    let active: Bool
    let onCode: (String) -> Bool
    let onFailure: () -> Void
    func makeUIViewController(context: Context) -> SalonCameraController {
        SalonCameraController(onCode: onCode, onFailure: onFailure)
    }
    func updateUIViewController(_ controller: SalonCameraController, context: Context) {
        controller.setActive(active)
    }
    static func dismantleUIViewController(_ controller: SalonCameraController, coordinator: ()) {
        controller.setActive(false)
    }
}

private final class SalonCameraController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
    private let session = AVCaptureSession()
    private let cameraQueue = DispatchQueue(label: "uk.co.salonmax.qr-camera")
    private var preview: AVCaptureVideoPreviewLayer?
    private var configured = false // Accessed only on cameraQueue.
    private var captured = false
    private let onCode: (String) -> Bool
    private let onFailure: () -> Void

    init(onCode: @escaping (String) -> Bool, onFailure: @escaping () -> Void) {
        self.onCode = onCode; self.onFailure = onFailure
        super.init(nibName: nil, bundle: nil)
    }
    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }
    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        let layer = AVCaptureVideoPreviewLayer(session: session)
        layer.videoGravity = .resizeAspectFill
        view.layer.addSublayer(layer)
        preview = layer
    }
    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        preview?.frame = view.bounds
        if let orientation = view.window?.windowScene?.interfaceOrientation,
           let connection = preview?.connection, connection.isVideoOrientationSupported {
            switch orientation {
            case .landscapeLeft: connection.videoOrientation = .landscapeLeft
            case .landscapeRight: connection.videoOrientation = .landscapeRight
            case .portraitUpsideDown: connection.videoOrientation = .portraitUpsideDown
            default: connection.videoOrientation = .portrait
            }
        }
    }
    func setActive(_ active: Bool) {
        cameraQueue.async { [self] in
            if active && !configured {
                session.beginConfiguration()
                guard let camera = AVCaptureDevice.default(for: .video),
                      let input = try? AVCaptureDeviceInput(device: camera), session.canAddInput(input) else {
                    session.commitConfiguration()
                    DispatchQueue.main.async { self.onFailure() }; return
                }
                session.addInput(input)
                let output = AVCaptureMetadataOutput()
                guard session.canAddOutput(output) else {
                    session.commitConfiguration()
                    DispatchQueue.main.async { self.onFailure() }; return
                }
                session.addOutput(output)
                output.setMetadataObjectsDelegate(self, queue: .main)
                guard output.availableMetadataObjectTypes.contains(.qr) else {
                    session.commitConfiguration()
                    DispatchQueue.main.async { self.onFailure() }; return
                }
                output.metadataObjectTypes = [.qr]
                session.commitConfiguration()
                configured = true
            }
            if active && configured {
                if !session.isRunning { session.startRunning() }
            } else if session.isRunning { session.stopRunning() }
        }
    }
    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput metadataObjects: [AVMetadataObject],
                        from connection: AVCaptureConnection) {
        guard !captured else { return }
        for case let object as AVMetadataMachineReadableCodeObject in metadataObjects {
            if let value = object.stringValue, onCode(value) {
                captured = true
                setActive(false)
                break
            }
        }
    }
}
