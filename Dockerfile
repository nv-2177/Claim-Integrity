FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 PRECEPT_STORE=/data/store PRECEPT_INCOMING=/data/incoming
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py *.csv *.json .coveragerc LIMITATIONS.md DATA.md ./
COPY ui ui
COPY ["human review", "human review"]
COPY docker-entrypoint.sh .
RUN useradd -m precept && mkdir -p /data && chown precept /data
USER precept
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import os, urllib.request as u; u.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health', timeout=2)"
ENTRYPOINT ["sh", "docker-entrypoint.sh"]
