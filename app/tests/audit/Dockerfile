# The audit runner: headless Chromium (Playwright) + numpy/scipy for the measurements.
# Built once on the test host as djpro-audit-runner; audit.sh rebuilds it when this file changes.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends libatomic1 >/dev/null \
    && pip install -q --root-user-action=ignore playwright numpy scipy \
    && python -m playwright install --with-deps chromium >/dev/null \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /audit
