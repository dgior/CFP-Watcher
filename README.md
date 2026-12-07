# cfp-watcher

Herramienta CLI en Python para monitorear, normalizar, filtrar y alertar convocatorias técnicas de nicho (Call for Papers de workshops en sistemas distribuidos, grants de software libre y fellowships de investigación) desde feeds RSS/Atom, páginas HTML y endpoints JSON.

Evita revisar decenas de sitios manualmente o recibir alertas repetidas manteniendo un historial local de elementos procesados en SQLite.

## Arquitectura y flujo

Cada ejecución del comando `cfp-watcher` sigue este pipeline lineal:

1. **Configuración (`config.py`)**: carga fuentes y reglas de filtrado desde `config/sources.yaml` junto con credenciales desde `.env`.
2. **Recolección (`collectors/`)**: consulta cada fuente habilitada según su tipo (`rss`, `html` o `json`). Si una fuente falla por red o formato, registra un warning y continúa con las demás.
3. **Normalización (`models.py`)**: convierte cada entrada en un `Opportunity` con título, organización, fecha límite, modalidad, enlace, fuente y un `uid` determinista (SHA-256 sobre URL normalizada + título).
4. **Deduplicación (`storage.py`)**: consulta SQLite y descarta cualquier `uid` ya visto en corridas anteriores o repetido dentro del mismo lote.
5. **Filtrado y scoring (`filter.py`)**: aplica reglas deterministas (fecha límite vigente, exclusión de palabras clave, modalidad permitida y puntaje por coincidencias). Si `LLM_API_KEY` está configurada, realiza un paso adicional de clasificación y resumen breve; ante cualquier error de API o ausencia de clave, continúa solo con el puntaje local.
6. **Alertas (`notifier.py`)**: envía las oportunidades relevantes a Telegram o Discord (o las imprime en consola con `--dry-run`) y persiste el estado en SQLite únicamente cuando la entrega tuvo éxito.

## Requisitos e instalación

- Python 3.11 o superior.

```bash
git clone <url-del-repositorio>
cd cfp-watcher
python -m venv .venv
```

En Linux/macOS:

```bash
source .venv/bin/activate
pip install -e ".[dev]"
```

En Windows (PowerShell):

```powershell
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Configuración

1. Copia el archivo de ejemplo de variables de entorno:

```bash
cp .env.example .env
```

Variables principales en `.env`:

- `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID`: credenciales para enviar alertas a Telegram.
- `DISCORD_WEBHOOK_URL`: URL del webhook si prefieres alertas en Discord.
- `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`: opcionales para usar un endpoint compatible con OpenAI en el filtrado/resumen. Si `LLM_API_KEY` queda vacío, el sistema funciona únicamente con reglas locales.
- `CFP_DB_PATH` y `CFP_CONFIG_PATH`: rutas por defecto para la base SQLite y el archivo YAML.

2. Ajusta `config/sources.yaml` según las fuentes y filtros que te interesen:

- `filters`: define `min_score`, `max_days_until_deadline`, `allow_missing_deadline`, `allowed_modalities`, `include_keywords` y `exclude_keywords`.
- `sources`: lista de fuentes con `type` (`rss`, `html` o `json`), `url`, `category`, `default_modality` y `selectors` (selectores CSS para `html` o rutas de campo con puntos para `json`).

## Uso

Ejecución estándar (lee configuración, filtra, notifica por Telegram/Discord y guarda en SQLite):

```bash
cfp-watcher
```

Modo de prueba sin enviar webhooks ni escribir en SQLite:

```bash
cfp-watcher --dry-run
```

Especificar una base de datos distinta, archivo de configuración o puntaje mínimo:

```bash
cfp-watcher --config config/sources.yaml --db-path /tmp/cfp_test.db --min-score 3 --dry-run
```

## Tests y automatización

Para ejecutar la suite de pruebas unitarias:

```bash
pytest -v
```

Ejemplo de tarea diaria con `cron` (8:00 AM):

```cron
0 8 * * * cd /ruta/a/cfp-watcher && /ruta/a/cfp-watcher/.venv/bin/cfp-watcher >> /var/log/cfp-watcher.log 2>&1
```

Ejemplo mínimo en GitHub Actions (`.github/workflows/watch.yml`) guardando la base SQLite en caché entre ejecuciones:

```yaml
name: Watch CFPs
on:
  schedule:
    - cron: "0 13 * * *"
  workflow_dispatch:

jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - uses: actions/cache@v4
        with:
          path: data/cfp_watcher.db
          key: cfp-db-${{ github.run_id }}
          restore-keys: cfp-db-
      - run: pip install -e .
      - env:
          TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}
          TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}
          DISCORD_WEBHOOK_URL: ${{ secrets.DISCORD_WEBHOOK_URL }}
          LLM_API_KEY: ${{ secrets.LLM_API_KEY }}
        run: cfp-watcher
```

## Limitaciones conocidas y próximos pasos

- **Sitios renderizados con JavaScript**: `collectors/html.py` usa `httpx` + `BeautifulSoup`, por lo que páginas SPA que dependen de JS en el cliente no devuelven elementos hasta añadir un adaptador opcional con Playwright o consultar directamente sus APIs internas.
- **Extracción heurística de fechas**: algunos feeds RSS no incluyen una etiqueta estructurada de fecha límite y esta se infiere del texto (`deadline:` / `due:`); convocatorias con redacción ambigua pueden quedar con fecha `N/A`.
- **Próximos pasos**: agregar adaptadores específicos para sitios académicos frecuentes (p. ej. `researchr.org` o tableros de CNCF/LFX) y un subcomando CLI para inspeccionar o exportar las oportunidades guardadas en SQLite.
