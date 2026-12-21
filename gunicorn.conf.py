"""Also apply threaded service capacity when the host overrides the Procfile."""
worker_class = 'gthread'
threads = 8
workers = 2
timeout = 60
# OAuth codes and one-time owner links belong in query strings, never access logs.
access_log_format = '%(h)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s'
