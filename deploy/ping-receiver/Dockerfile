FROM python:3.12-slim
RUN pip install --no-cache-dir "psycopg[binary]==3.2.*"
COPY receiver.py /receiver.py
USER 1000
EXPOSE 8790
CMD ["python3", "-u", "/receiver.py"]
