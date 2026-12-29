# CORPUS-09 — EPUB

**Estado:** implementado en el worktree `feat/corpus-pipeline`; sin commit ni push al guardar este plan.

**Fuente:** `CORPUS_PIPELINE_SPEC.md`, lote 09 y §7.2. El checkout y los contratos implementados prevalecen sobre propuestas históricas.

**Dependencia:** CORPUS-03 (preflight ZIP/XML), CORPUS-07 (vistas TXT/Markdown), CORPUS-08 (XHTML estricto). Reutiliza `DocumentIR` 1.1, `SourceRecord`, `SnapshotStore`, calidad, permisos y manifiestos documentales 1.1; no crea otro runner.

## Contrato y alcance

- `.epub` requiere firma ZIP, preflight seguro y `extraction.formats` con `epub` explícito. La admisibilidad no concede permisos ni autoriza entrenamiento.
- `EpubExtractor` valida `mimetype`, `META-INF/container.xml`, OPF, manifest y referencias del `spine`. Recorre recursos XHTML lineales en el orden del `spine`, no en orden de nombre. Omite `nav` y `linear="no"` para evitar duplicar índice; conserva las notas que estén en XHTML lineal mediante el perfil `document`.
- Los miembros se leen bajo límites de entradas, bytes comprimidos/descomprimidos, razón, XML y profundidad. Se prohíben rutas fuera del ZIP, symlinks, DTD, entidades externas y referencias remotas. `encryption.xml` bloquea recursos textuales lineales cifrados; una fuente ofuscada no bloquea por sí sola el texto.
- Cada bloque mantiene un localizador con el miembro EPUB y procedencia de la fuente original. Revisión, snapshot y vistas se derivan del mismo IR. Un EPUB sin texto extraíble devuelve `EMPTY_TEXT`.

## Ejecución y archivos

1. [x] Añadir `mason/data/extractors/archive.py` como frontera ZIP/XML acotada compartida.
2. [x] Añadir `mason/data/extractors/epub.py` y reutilizar `XhtmlExtractor` sin descargar recursos ni ejecutar código.
3. [x] Habilitar formato explícito en configuración, inventario, dispatch, manifiestos y exports de `mason.data`; conservar los digests históricos TXT/Markdown/HTML.
4. [x] Añadir fixtures sintéticos y documentación en `tests/data/test_structured_archives.py` y `docs/data/epub-docx.md`.

## Verificación y límites

La suite de datos de Python 3.13 pasó **87 pruebas**; el archivo de pruebas estructuradas pasó **7 pruebas**, incluyendo orden de spine, nav, cifrado textual y de fuentes, imagen sin texto, cuotas, traversal, XML hostil e integración con `verify_run`. `uv lock --check --offline` y `git diff --check` pasaron. La suite global se interrumpió tras más de diez minutos dentro de un `COMMIT` SQLite de `tests/constitution/test_judges.py`; no se obtuvo resultado global.

**Pendiente:** EPUB fixed layout, OCR/imagen, MathML semántico, CSS, medios y fidelidad de notas no lineales. Un ítem lineal no XHTML se diagnostica como `EPUB_UNSUPPORTED_SPINE_ITEM`; no se reconstruye. No hay permiso de uso ni autoridad normativa implícitos.
