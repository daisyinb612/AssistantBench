# Both targets use runbench/ as the build context. No repository .env, GT or media.
FROM python:3.12-slim AS common
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
RUN pip install --no-cache-dir websockets==15.0.1 python-dotenv==1.2.1
COPY input_time.py model_config.py ./runbench/
COPY api_direct/ ./runbench/api_direct/

FROM common AS baseline
COPY model_list_nokey.json ./runbench/
COPY methods/output.py ./runbench/methods/
RUN mkdir -p /app/input /app/output

FROM common AS verifier
COPY score_online.py ./runbench/
COPY harbor_baseline/verify.py harbor_baseline/metric.py ./runbench/harbor_baseline/
COPY harbor_baseline/test.sh /tests/test.sh
RUN chmod +x /tests/test.sh
