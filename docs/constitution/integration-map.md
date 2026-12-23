# Mapa de integración constitucional de Mason (CAI-00)

- **Fecha:** 22 de diciembre de 2026
- **Lote:** CAI-00 — reconocimiento e integración del fork
- **Alcance:** inventario del checkout, baseline reproducible, fronteras entre subsistemas y puntos de integración reales o pendientes. No implementa CAI-01 ni módulos constitucionales.

## 1. Checkout inspeccionado

- Rama: `main`.
- Commit: `f16b2ad` (`Add dependencies`).
- Al iniciar la inspección no había cambios rastreados; estaban sin seguimiento `AGENTS.md`, `CORPUS_PIPELINE_SPEC.md`, `MASON_CONSTITUTIONAL_AI_SPEC.md` y `plans/`.
- Las dos especificaciones son propuestas de diseño. Su contenido se contrastó con el código y la configuración, no se tomaron sus nombres de módulos como APIs existentes.

## 2. Inventario verificado

### 2.1 Código existente

| Ruta o símbolo | Estado real | Evidencia e implicación |
|---|---|---|
| `mason/__init__.py` | Existente | Solo define `__version__ = "0.1.0"`. Importar `mason` no carga modelos ni la CLI. |
| `mason/cli.py` | Existente | App Typer `app`; registra `merge`, `chat` y `export` en `mason/cli.py:43-45`. Importa `merge`, `chat` y `convert_to_gguf` en el nivel superior (`mason/cli.py:5-7`), por lo que importar la CLI arrastra dependencias de modelos e inferencia. No registra `run` ni comandos constitucionales. |
| `mason/cli.py:version_callback` | Existente | Gestiona `--version`/`-v` mediante `__version__`. |
| `mason/chat.py:chat` | Existente | Comando de inferencia local. Importa `torch`, `transformers`, `typer` y `rich` al cargar el módulo (`mason/chat.py:1-4`). No debe ser importado por el núcleo constitucional. |
| `mason/merge.py:merge` | Existente | Comando de fusión de adaptador LoRA. Importa `torch`, `transformers` y `peft` de forma diferida dentro de `merge` (`mason/merge.py:16-18`). Es un precedente de carga perezosa, no una API reutilizable por el núcleo. |
| `mason/convert.py:convert_to_gguf` | Existente, no funcional | Comando `export`. Importa `llama_cpp` en el nivel superior (`mason/convert.py:3`) y termina en `raise NotImplemented` (`mason/convert.py:36`). No confundir esta exportación de modelos con la futura compilación/exportación constitucional. |
| `mason/constitution/`, `mason/data/`, `mason/contracts/` | Ausentes | No existen en este checkout. Cualquier ruta de esas familias en las especificaciones es propuesta. |
| `mason run`, Task API, `tasks.py` | Ausentes | El README describe `mason run pipeline.yaml [task]` como visión; no hay comando, runner ni API de tareas en el código. |
| Configuración YAML de proyecto, proveedores, integración BeaverDB, seguimiento experimental | Ausentes | No hay archivos de configuración ni código que use esas piezas. `beaver-db` y `lingo-ai` solo aparecen declarados en `pyproject.toml` y `uv.lock`. |
| Suite de pruebas | Ausente | No hay `tests/`, `test/` ni archivos `test_*.py`/`*_test.py` rastreados o en disco. No existe una suite que ejecutar. |

### 2.2 Empaquetado y dependencias declaradas

| Elemento | Estado verificado |
|---|---|
| Distribución y paquete | `mason-ai==0.1.0`, paquete `mason`, build backend Hatchling con `packages = ["mason"]`. |
| Python | `requires-python = ">=3.13"` en `pyproject.toml` y en la raíz de `uv.lock`; `.python-version` contiene `3.13`. |
| Entrada CLI | `mason = "mason.cli:app"`; raíz única existente. |
| Dependencias directas declaradas | `beaver-db>=1.0.0`, `lingo-ai>=0.3.1`, `llama-cpp-python>=0.3.16`, `peft>=0.18.0`, `rich>=14.2.0`, `transformers>=4.57.1`, `typer>=0.20.0`, `unsloth>=2025.11.3`. No hay `optional-dependencies` ni grupo de desarrollo. |
| `uv.lock` | Versión 1, 109 paquetes resueltos; la entrada raíz `mason-ai` refleja las mismas dependencias directas. `pytest` y `jsonschema` no están en el lock. `pyyaml` aparece como dependencia transitiva (por ejemplo de `transformers`/`peft`), no declarada directamente. `uv lock --check` pasa. |
| `beaver-db` | Declarado en el lock como versión `1.0.0`, con dependencias `numpy`, `pydantic`, `rich`, `typer`. Ningún archivo de `mason/` lo importa o usa. El lock no demuestra transacciones, CAS, integridad referencial, migraciones ni versionado de entidades. |
| `lingo-ai` | Declarado en el lock como versión `0.3.1`, con dependencias `openai`, `pydantic`. Ningún archivo de `mason/` lo importa o usa. No se verificó su API real ni su encaje como proveedor. |
| Unsloth | El README lo presenta como soporte opcional instalable con un extra; `pyproject.toml` lo declara como dependencia directa obligatoria. Es una discrepancia de empaquetado documentada, no corregida en CAI-00. |
| README | Describe visión amplia (ingestión, generación sintética, HITL/TUI, evaluación, BeaverDB, `mason run`, exportación). El propio README advierte que está en obra; no es evidencia de implementación. |

### 2.3 Importaciones reales del paquete

| Archivo | Importaciones de nivel superior | Importaciones locales |
|---|---|---|
| `mason/__init__.py` | Ninguna | Ninguna |
| `mason/cli.py` | `typer`, `typing`, `mason`, `mason.merge`, `mason.chat`, `mason.convert` | Ninguna |
| `mason/chat.py` | `torch`, `transformers`, `typer`, `rich.console` | Ninguna |
| `mason/merge.py` | `os`, `typer`, `rich.console` | `torch`, `transformers`, `peft` dentro de `merge` |
| `mason/convert.py` | `typer`, `rich.console`, `llama_cpp`, `pathlib`, `typing_extensions` | Ninguna |

Consecuencia directa: `import mason` es ligero, pero `import mason.cli` no lo es. El núcleo constitucional no debe depender de `mason.cli`, `chat`, `merge` ni `convert`; toda integración con la CLI debe ser un adaptador exterior y diferido.

## 3. Baseline ejecutado

Entorno de la inspección: Linux x86_64; Python del sistema `/usr/bin/python3` 3.12.3; `uv` 0.10.2; Python gestionado 3.13.12 disponible en `/home/robe/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin/python3.13`. No se instalaron dependencias ni se descargaron modelos.

| Comprobación | Comando reproducible | Resultado |
|---|---|---|
| Consistencia del lock | `uv lock --check` | Exit 0; `Using CPython 3.13.12`; `Resolved 109 packages`. |
| Compilación de todo `mason/*.py` | Compilar cada archivo con el Python gestionado 3.13.12 usando `compile(source, path, "exec")` | Exit 0; 5 módulos compilados. |
| Importación del paquete base | `PYTHONPATH=. <python3.13> -c 'import mason; print(mason.__version__)'` | Exit 0; `0.1.0`. No carga módulos de modelos. |
| Importación de la CLI | `PYTHONPATH=. <python3.13> -c 'import mason.cli'` | Falla con `ModuleNotFoundError: No module named 'typer'`. El entorno del proyecto no está materializado; por la misma razón no se ejecutó `mason --help`. No es un fallo de lógica del comando. |
| Módulos ausentes | `importlib.util.find_spec` para `mason.constitution` y `mason.data` | Ambos devuelven `None`. |
| Descubrimiento de pruebas | `PYTHONPATH=. <python3.13> -m unittest discover -p 'test*.py'`; búsqueda de rutas de test y `git ls-files` | `Ran 0 tests`; 0 archivos de prueba rastreados; 0 rutas de prueba en disco. No hay suite preexistente. |

Disponibilidad observada en el Python del sistema: no se encontraron módulos importables con los nombres `typer`, `transformers`, `peft`, `torch`, `llama_cpp`, `unsloth`, `beaver`, `lingo_ai` ni `pytest`. `rich` y `yaml` del sistema no forman parte del entorno del proyecto y no se usaron como dependencias de ejecución.

## 4. Flujos reales y futuros

```mermaid
flowchart LR
  Init["mason.__init__<br/>existente: solo versión"]:::existing
  CLI["mason.cli:app<br/>existente"]:::existing
  Chat["mason.chat<br/>existente"]:::existing
  Merge["mason.merge<br/>existente"]:::existing
  Convert["mason.convert<br/>existente: stub"]:::existing
  Heavy["torch / transformers / peft / llama_cpp"]:::external

  CLI -->|"import superior"| Chat
  CLI -->|"import superior"| Merge
  CLI -->|"import superior"| Convert
  Chat --> Heavy
  Merge -.->|"import diferido"| Heavy
  Convert --> Heavy
  CLI -.->|"import superior"| Heavy

  Contracts["mason.contracts<br/>propuesto CAI-01"]:::proposed
  Core["mason.constitution.core<br/>propuesto CAI-01"]:::proposed
  Sources["mason.constitution.sources<br/>propuesto CAI-03"]:::proposed
  Data["mason.data / DocumentIR<br/>propuesto posterior"]:::proposed
  Providers["proveedores fake / adaptador<br/>propuesto CAI-04"]:::proposed
  Persistence["repositorio / RunStore<br/>propuesto CAI-02"]:::proposed
  Tasks["Task API / mason run<br/>ausente"]:::absent

  Core --> Contracts
  Sources --> Contracts
  Data -.-> Contracts
  Core -.->|"referencias de fuente"| Sources
  Data -.->|"DocumentIR autorizado"| Sources
  Core -.-> Providers
  Core -.-> Persistence
  Tasks -.->|"adaptador futuro"| Core
  CLI -.->|"sin segunda raíz CLI"| Tasks

  classDef existing fill:#e8f4ff,stroke:#2563eb,color:#111
  classDef proposed fill:#fef9c3,stroke:#a16207,color:#111
  classDef absent fill:#fee2e2,stroke:#b91c1c,color:#111
  classDef external fill:#f3f4f6,stroke:#6b7280,color:#111
```

| Borde o contrato | Estado | Decisión o límite |
|---|---|---|
| `mason.constitution.core` | Propuesto para CAI-01 | Tipos, validación y JSON canónico del dominio constitucional. Solo biblioteca estándar; sin modelos, red, GPU ni CLI. |
| `mason.contracts` | Propuesto para CAI-01 | Contrato neutral compartido para fuente/revisión, `EvidenceSpan`, finalidad/permisos y canonicalización/digest. No pertenece a Data Curation ni a Constitutional AI. |
| Data Curation / `DocumentIR` | Propuesto y ausente | Extracción, bloques, normalización, snapshots y resolución/verificación de spans. Se implementará en su propio subsistema; Constitutional AI lo consume mediante puerto/adaptador en CAI-03. |
| Puente de fuentes constitucionales | Propuesto para CAI-03 | Adapta `DocumentIR` o texto UTF-8 autorizado hacia los contratos compartidos. No crea otro parser ni otro árbol documental. La autoridad normativa se añade solo desde el harness. |
| Proveedores LLM/embeddings | Ausente | CAI-04 definirá el puerto y empezará por un proveedor falso determinista; `lingo-ai` es candidato declarado, no una API verificada. La red será opt-in por proyecto/fuente. |
| Persistencia y seguimiento | Ausente | CAI-02 evaluará `beaver-db` y la futura capa de tracker de Mason; si no cumple, usará el fallback local acordado detrás de puertos. No se crea otro tracker en CAI-00/01. |
| Task API y CLI | Ausente | CAI-01 expone API Python en `mason.constitution`. No se añade `mason run` ni una segunda CLI. La integración futura reutiliza `mason.cli:app` o el runner común cuando existan. |
| Evaluación y compilación | Propuestas para fases posteriores | CAI-12/17/18/21 en la especificación. No hay implementación ni stubs en este lote. |

## 5. Frontera con Data Curation y contrato compartido

La especificación constitucional y `CORPUS_PIPELINE_SPEC.md` son compatibles si se mantienen estas separaciones:

1. **Contrato compartido neutral (`mason.contracts`).** Contiene, como mínimo, los valores inmutables que cruzan la frontera:
   - `SourceRecord`: identidad de proyecto/fuente/revisión, documento, procedencia y metadatos comunes, huella del original y permisos declarados.
   - `DocumentRevision`: identidad de la revisión documental, fuente, hashes canónicos/derivados, procedencia y referencia de almacenamiento cuando exista.
   - `EvidenceSpan`: referencia exacta a `source_id`, revisión documental, `document_id`, `revision_id`, `derived_sha256`, `block_id`, offsets Unicode, hash del extracto y localizadores opcionales.
   - `SourcePermission`: finalidad (`knowledge`, `constitutional_sources`, `training`, `evaluation`), estado (`allowed`, `denied`, `review_required`, `unknown`), alcance y `allow_remote_processing` independiente y desactivado por defecto.
   - Utilidades de JSON canónico y digest SHA-256 compartidas por ambos subsistemas.

   `DocumentIR`, los bloques, extractores, normalización y `ArtifactManifest` completos se incorporan cuando los lotes de curaduría/artefactos los necesiten; no se crean módulos vacíos ni tipos duplicados. Si un lote posterior necesita ampliar este contrato, debe hacerlo mediante una revisión explícita y compatible.

2. **Propiedad de Data Curation.** Extraer texto sin OCR, conservar bloques, normalizar sin reescribir semántica, producir snapshots inmutables de `DocumentIR`, resolver offsets y verificar hashes de extractos contra la revisión exacta. Data Curation no asigna autoridad normativa ni interpreta normas.

3. **Propiedad de Constitutional AI.** Interpretar normativa, mantener autoridad, vigencia, ámbitos, candidatos, relaciones, conflictos, deliberación, versiones, ratificación y evaluación. No reextrae texto ni crea un segundo `DocumentIR`.

4. **Reglas de evidencia y privacidad.** Los offsets de `EvidenceSpan` son índices de puntos de código Unicode del texto exacto del bloque normalizado (base 0, fin exclusivo), nunca bytes UTF-8 ni índices de Markdown serializado. Un cambio de normalización crea una revisión nueva; no se redirige silenciosamente un span antiguo. Los estados de acceso/versión faltante deben producir diagnósticos explícitos (`SOURCE_REVISION_UNAVAILABLE`, `SOURCE_SPAN_MISMATCH`, `SOURCE_ACCESS_DENIED`, entre otros). Calidad de extracción, permiso de uso, autoridad normativa y aprobación humana son dimensiones independientes.

5. **Decisión abierta de semántica.** La taxonomía exacta de autoridad y precedencia, el vocabulario de roles y la política de permisos por proyecto quedan para la configuración y gobierno del proyecto; los nombres de la especificación son ejemplos, no un orden universal. Los campos exactos del contrato compartido se concretarán y validarán en CAI-01/03 sin romper esta propiedad.

## 6. Riesgos y asuntos abiertos

1. **Empaquetado pesado y discrepancia de Unsloth.** El README promete Unsloth opcional, pero `pyproject.toml` lo declara dependencia directa. Cambiar extras, dependencias globales o la instalación base requiere decisión explícita del mantenedor; CAI-00 no lo modifica.
2. **Entorno no materializado.** El Python del sistema es 3.12.3 y no tiene las dependencias del proyecto; el Python gestionado 3.13.12 permite compilar e importar el paquete base. La CLI no pudo ejecutarse sin `typer`. No se instalaron paquetes pesados para este reconocimiento.
3. **Sin suite ni herramienta de test declarada.** No existen pruebas ni `pytest` en el lock. CAI-01 debe añadir pruebas propias; se propone `unittest` de la biblioteca estándar para no introducir dependencias globales.
4. **CLI acoplada a imports pesados.** `mason/cli.py` importa `chat` y `convert` en el nivel superior. El núcleo constitucional debe permanecer aislado; una futura limpieza de imports perezosos de la CLI es un cambio separado que requiere revisión.
5. **Dependencias declaradas no equivalen a capacidades.** `beaver-db` y `lingo-ai` no tienen código de integración. No se asumieron transacciones, CAS, persistencia, proveedor ni seguimiento por su mera presencia en `pyproject.toml`/`uv.lock`.
6. **Contratos aún ausentes.** Task API, YAML de aplicación, `DocumentIR`, proveedores y persistencia son diseño. CAI-00 fija las fronteras y evita crear APIs simuladas.
7. **Especificaciones sin seguimiento.** Las dos specs y los planes estaban sin trackear al inspeccionar; las decisiones aprobadas deben quedar registradas en `docs/constitution/` y no confundirse con implementación.

## 7. Evidencia de cierre de CAI-00

- Inventario y baseline: este archivo.
- Decisiones de integración: `docs/constitution/adr/0001-constitutional-integration.md`.
- Registro de estado por lote: `docs/constitution/implementation-status.md`.
- No se modificó código de `mason/` ni dependencias en CAI-00.
