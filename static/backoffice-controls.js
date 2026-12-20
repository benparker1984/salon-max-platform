// Reattach the existing Pi model controls after a background region refresh.
document.addEventListener('salonmax:region-updated', event => {
  if (event.detail.region !== 'backoffice-content' || typeof populateSunbedModelSelect !== 'function') return;
  document.querySelectorAll('.sunbed-model').forEach(populateSunbedModelSelect);
  document.querySelectorAll('.sunbed-manufacturer').forEach(select => {
    if (select.dataset.refreshBound) return;
    select.dataset.refreshBound = 'true';
    select.addEventListener('change', () => {
      const model = select.closest('form').querySelector('.sunbed-model');
      model.dataset.selectedModel = '';
      populateSunbedModelSelect(model);
    });
  });
});
