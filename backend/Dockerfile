FROM python:3.12-slim
WORKDIR /srv
COPY requirements-server.txt .
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ -r requirements-server.txt
COPY app ./app
RUN mkdir -p /srv/data
ENV MEMORY_DB=/srv/data/memory.db
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
