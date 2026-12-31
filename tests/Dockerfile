FROM python:3.14
COPY requirements_test.txt /tmp/
# Use the dependency versions that this Home Assistant release was made for.
RUN pip install --no-cache-dir -r /tmp/requirements_test.txt \
 && pip install --no-cache-dir $(grep -E "^(bleak|bluetooth-auto-recovery|habluetooth)==" /usr/local/lib/python3.14/site-packages/homeassistant/package_constraints.txt)
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /work
