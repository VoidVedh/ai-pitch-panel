FROM mcr.microsoft.com/playwright/python:v1.52.0-noble

RUN useradd --create-home --uid 10001 explorer
WORKDIR /app
COPY pitch_panel/explorer_worker.py /app/explorer_worker.py
RUN chown -R explorer:explorer /app

USER explorer
ENTRYPOINT ["python", "/app/explorer_worker.py"]
