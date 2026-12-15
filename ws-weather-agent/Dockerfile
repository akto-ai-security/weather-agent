FROM python:3.12-slim
RUN pip install --no-cache-dir websockets==16.0
WORKDIR /app
COPY agent.py .
CMD ["python", "-u", "agent.py"]
