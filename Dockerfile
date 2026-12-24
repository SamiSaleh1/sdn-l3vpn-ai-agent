# Image of the controller. See docs/docker.md.
FROM python:3.12-slim

WORKDIR /app

# The libraries come first: Docker keeps this step while the list does not change.
COPY requirements-controller.txt .
RUN pip install --no-cache-dir -r requirements-controller.txt

COPY yang/ yang/
COPY controller/ controller/

# The controller does not run as root (the administrator user).
RUN useradd --uid 10001 --no-create-home controller \
    && mkdir /data \
    && chown controller /data
USER 10001

# /data keeps the list of VPN services. /certs/ca.pem is given when the container starts.
ENV PYTHONUNBUFFERED=1 SDN_DB=/data/sdn.db SDN_CA_FILE=/certs/ca.pem
VOLUME /data
EXPOSE 8000

CMD ["uvicorn", "--factory", "controller.api:create_app", "--host", "0.0.0.0", "--port", "8000"]
