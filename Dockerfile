FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Utilisateur sans privilèges ; le dossier des photos appartient à cet utilisateur.
RUN useradd --system --uid 10001 viim && mkdir -p /app/data/photos && chown -R viim /app/data
USER viim

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"

# Un seul processus : la limitation des essais de connexion est gardée en mémoire.
# --proxy-headers : l'adresse IP réelle du visiteur vient de Traefik (nécessaire pour cette limitation).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
