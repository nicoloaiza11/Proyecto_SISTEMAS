FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn whitenoise

COPY . .
RUN SOLTAT_ENTORNO=desarrollo DB_ENGINE=sqlite python manage.py collectstatic --noinput

CMD exec gunicorn wsgi_prod:application --bind 0.0.0.0:${PORT} --workers 2 --threads 4 --timeout 60
