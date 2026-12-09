FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY templates/ templates/
COPY static/ static/

# Run as a normal user; /data is where clips live (a Docker volume).
# The user needs a home folder: gunicorn 27+ keeps its control socket there.
RUN useradd --system --create-home clipboard \
    && mkdir /data \
    && chown clipboard /data
USER clipboard

ENV CLIPBOARD_DATA_DIR=/data
EXPOSE 5000

CMD ["gunicorn", "--workers", "2", "--bind", "0.0.0.0:5000", "--timeout", "120", "app:create_app()"]
