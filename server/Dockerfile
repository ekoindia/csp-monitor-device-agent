FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --system --uid 10001 --no-create-home app && chmod +x /app/docker-entrypoint.sh
# CSP_MONITOR_SECRET_KEY must be passed in at run time, e.g.:
#   docker run -e CSP_MONITOR_SECRET_KEY="<a real random secret>" ...
# Never hardcode it here - app.py falls back to a dev-only default if unset.
EXPOSE 5100
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["waitress-serve", "--host=0.0.0.0", "--port=5100", "app:app"]
