# Keel: Postgres 19 + pgvector and Keel's own door, in one container. The data directory is a mounted folder.
FROM docker.io/library/python:3.12-slim
RUN groupadd -r postgres --gid=999 && useradd -r -g postgres --uid=999 --home-dir=/var/lib/postgresql postgres
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
 && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc | gpg --dearmor -o /usr/share/keyrings/pgdg.gpg \
 && . /etc/os-release \
 && echo "deb [signed-by=/usr/share/keyrings/pgdg.gpg] http://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
    > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends postgresql-19 postgresql-19-pgvector \
 && apt-get purge -y curl gnupg && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
ENV PATH=/usr/lib/postgresql/19/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PGDATA=/data/pg
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY keel/ ./keel/
# only what the install commands hand to customers: skills/ also holds our own skills and the founder's rules
COPY skills/project-plan/ ./skills/project-plan/
COPY skills/atlas/ ./skills/atlas/
COPY skills/sheet/ ./skills/sheet/
COPY skills/onboarding/ ./skills/onboarding/
COPY skills/rules-section.md ./skills/rules-section.md
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 755 /usr/local/bin/entrypoint.sh \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin keel
EXPOSE 8700
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
