ARG BASEIMAGE=6.0.8.50

#########################
# 1. Base stage
########################################################################
FROM ctezlifrn/avaintegrationbase:$BASEIMAGE AS base

# django-suap-auth 1.8.17: a base fixa 1.8.16; remover quando o metapackage subir (issue #139)
RUN uv pip install --system \
        django-compressor django-sass-processor 'prometheus-client>=0.22,<1' \
        'django-suap-auth==1.8.17'


#########################
# 2. Build stage
########################################################################
FROM base AS build

# Fonte única da versão: settings/project.py lê /app/pyproject.toml
COPY --chown=root:app pyproject.toml /app/pyproject.toml
COPY --chown=root:app src /app/src
WORKDIR /app/src

RUN python manage.py collectstatic --noinput -v 0 \
    && find /app/static -type d -name "__pycache__" -exec rm -rf {} + \
    && find /usr/local/lib/python3.14/site-packages/ -type d -name "__pycache__" -exec rm -rf {} + \
    && ls -l /app/static


#########################
# 3. Production stage
########################################################################
FROM base AS production

# local, test ou production (o workflow informa conforme a tag); sem o build-arg, local
ARG APP_ENVIRONMENT=local
ENV APP_ENVIRONMENT=$APP_ENVIRONMENT

COPY --chown=root:app --from=build /app /app

USER app
EXPOSE 8000
WORKDIR /app/src
ENTRYPOINT []

CMD ["sh", "./gunicorn-entrypoint.sh"]


#########################
# 4. Development stage (Ferramentas locais)
########################################################################
FROM base AS development

RUN uv pip install --system \
        black ruff doc8 pytest pytest-cov python-dotenv pytest-coverage-gate pytest-django \
        Werkzeug django-debug-toolbar debugpy ipython

ARG APP_ENVIRONMENT=local
ENV APP_ENVIRONMENT=$APP_ENVIRONMENT
# No docker-compose de desenvolvimento o pyproject.toml também é montado em /app (mantém a versão atual)
COPY --chown=root:app pyproject.toml /app/pyproject.toml

WORKDIR /app/src
USER app
EXPOSE 8000
CMD  ["python", "manage.py", "runserver_plus", "0.0.0.0:8000"]
