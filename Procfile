web: gunicorn --chdir backend privai_django.wsgi:application --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 600 --log-level info
release: python backend/manage.py migrate --noinput
worker: cd backend && celery -A privai_django worker --concurrency=1 --loglevel=WARNING
dispatcher: python backend/manage.py recover_documents --watch
