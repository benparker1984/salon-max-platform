web: gunicorn --workers 2 --threads 8 --worker-tmp-dir /dev/shm --bind 0.0.0.0:${PORT:-8080} app:app
