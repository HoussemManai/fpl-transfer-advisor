# Airflow for the FPL pipeline.
# The pipeline gets its own Python environment (pipeline-venv), so its libraries (pandas, dbt, psycopg)
# never conflict with Airflow's own. The DAG calls that environment's Python.
FROM apache/airflow:3.4.0-python3.13

USER root
# git: extract syncs the source repo with git fetch + reset
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && apt-get autoremove -yqq --purge && apt-get clean && rm -rf /var/lib/apt/lists/*

USER airflow
# dbt needs dbt-core-experimental-parser, published on PyPI only as a small installer that silently downloads
# a ~50 MB binary from GitHub while pip runs. Download it here instead, in its own step: progress is shown,
# failed downloads are retried, and Docker caches it, so a rebuild never downloads it again.
ARG DBT_PARSER_VERSION=2.0.15
RUN case "$(uname -m)" in aarch64|arm64) PLAT=manylinux_2_28_aarch64 ;; *) PLAT=manylinux_2_28_x86_64 ;; esac \
 && FILE=dbt_core_experimental_parser-${DBT_PARSER_VERSION}-py3-none-${PLAT}.whl \
 && URL=https://github.com/dbt-labs/dbt/releases/download/v${DBT_PARSER_VERSION}/${FILE} \
 && mkdir -p /tmp/wheels \
 && if command -v curl >/dev/null; then curl -fL --retry 5 --retry-delay 3 --progress-bar -o /tmp/wheels/${FILE} ${URL}; \
    else python -c "import urllib.request,sys; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])" ${URL} /tmp/wheels/${FILE}; fi

COPY requirements.txt /tmp/pipeline-requirements.txt
RUN python -m venv /opt/airflow/pipeline-venv \
 && /opt/airflow/pipeline-venv/bin/pip install --no-cache-dir /tmp/wheels/*.whl -r /tmp/pipeline-requirements.txt
# the project folder is mounted from the host, owned by another user: let git work in it
RUN git config --global --add safe.directory '*'
