"""Also apply threaded service capacity when the host overrides the Procfile."""
worker_class = 'gthread'
threads = 8
workers = 2
timeout = 60
