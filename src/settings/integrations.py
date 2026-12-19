from sc4py.env import env_as_int

DEFAULT_HTTP_TIMEOUT = env_as_int("DJANGO_DEFAULT_HTTP_TIMEOUT", 5)

# Prazo total para reunir as respostas de todos os Moodles numa requisição (diários, progresso).
# O que não responder a tempo fica de fora e a página é exibida com os demais ambientes.
# Deve ficar abaixo do WORKER_TIMEOUT do Gunicorn e do timeout do navegador em /progresso (15s).
MOODLE_BATCH_DEADLINE = env_as_int("DJANGO_MOODLE_BATCH_DEADLINE", 12)
