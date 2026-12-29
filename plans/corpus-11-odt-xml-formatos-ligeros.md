# CORPUS-11 — ODT, XML/FB2 y formatos ligeros

**Estado:** implementado en el worktree `feat/corpus-pipeline` (CORPUS-11; sin commit ni push). **Fuente:** `CORPUS_PIPELINE_SPEC.md` §5, §7 y lote 11. El checkout y las decisiones del mantenedor prevalecen sobre esa propuesta.

## Objetivo y estado comprobado

Entregar extracción local y trazable de ODT, XML/FB2 y datos estructurados seleccionados explícitamente, sin interpretar campos arbitrarios como prosa. `mason/data/ingestion/scanner.py` ya reconoce `.odt` como ZIP y hace preflight ZIP/XML, pero `mason/data/config.py` solo admite `docx`, `epub`, `html`, `markdown`, `txt`, `xhtml`; `mason/data/pipelines/txt.py` no despacha ODT/XML/FB2/JSON/CSV. El paquete no tiene extractores de esos formatos. No hay CLI de datos ni Task API. `SourceRecord` y el pipeline actual modelan un documento por archivo.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Reutilizar y endurecer | `mason/data/extractors/archive.py`, `mason/data/ingestion/scanner.py` | ZIP/XML acotados, clasificación por firma y contenido, límites durante lectura, sin entidades externas ni rutas fuera del contenedor. |
| Crear | `mason/data/extractors/odt.py` | Leer `content.xml` de ODT válido en orden: títulos, párrafos, listas, tablas y notas; separar metadatos y estilos. |
| Crear | `mason/data/extractors/xml.py` o módulo equivalente | Perfiles explícitos y versionados para FB2 y un XML de campos seleccionado; ningún XML genérico se aplana por defecto. |
| Crear si el contrato se aprueba | `mason/data/extractors/records.py` | JSON/JSONL y CSV/TSV con campos textuales seleccionados, orden de registro y localizador por índice/campo. |
| Actualizar | `mason/data/config.py`, `mason/data/pipelines/txt.py`, `mason/data/extractors/__init__.py`, `mason/data/__init__.py`, `mason/data/reports/manifests.py` | Formatos opt-in, configuración validada, registro/dispatch y manifiestos dentro del runner existente. |
| Crear/actualizar | `tests/data/test_odt.py`, `tests/data/test_xml_records.py`, `docs/data/`, `AGENTS.md` | Fixtures sintéticos, contrato observable y límites. |

## Contrato propuesto

- **Selección y permisos:** exigir `extraction.formats` por formato, firma/contenido compatibles y `SourceRecord` exacto. Texto extraíble no implica permiso de entrenamiento, autoridad ni publicación. Conservar snapshots `DocumentIR` 1.1 y el gate actual de calidad, split y finalidad.
- **ODT:** verificar tipo MIME ODT y `content.xml`; recorrer bloques en orden real con namespaces conocidos. Conservar estructura de tablas/listas y texto visible de notas con localizadores de miembro/nodo. Marcar fórmulas, objetos, cambios o contenido gráfico no representables. No ejecutar macros ni abrir recursos externos.
- **XML/FB2:** FB2 tiene perfil de elementos conocido; un XML distinto exige perfil de campos y estructura explícito, versión y digest. Rechazar DTD, entidades y XInclude externos; no hacer XPath arbitrario sobre contenido no confiable. XML válido sin perfil autorizado es `UNSUPPORTED_FORMAT`, no prosa implícita.
- **JSON/CSV:** si no existe adaptador compartido al comenzar, diseñar selección de campos, codificación, delimitador/esquema y nulos de forma explícita. Un valor no seleccionado nunca entra en el texto. Mantener un documento por archivo como propuesta compatible; cada fila/campo lleva localizador estable. Cambiar a un documento por fila requeriría un contrato nuevo de identidades y manifiestos.
- **RTF:** su inclusión queda condicionada a verificar un parser con licencia y soporte Python 3.13, límites y fixtures; si no supera esa revisión, dejar `rtf` sin anunciar y emitir formato no soportado. No añadir conversión externa implícita.

## Pasos ordenados

1. **[x] 11.1 — Cerrar perfiles mínimos.** Fijar ODT (`odt-1`), FB2 (`fb2-1`), XML de campos (`fields-1`) y registros con campos explícitos, identidad un documento por archivo, localizadores por registro/campo, nulos y política de notas/metadatos antes de cambiar API pública. Decidir RTF no soportado por falta de parser aprobado en el lock.
2. **[x] 11.2 — Frontera de ingesta.** Añadir detección de extensión/firma para FB2, JSON/JSONL y CSV/TSV, y preflight ODT/XML bajo cuotas; rechazar extensión falsa, symlink, ZIP hostil, DTD, XInclude y codificación incierta sin entregar bytes al extractor.
3. **[x] 11.3 — Extractores incrementales.** Implementar ODT, después FB2, después el perfil XML explícito y JSON/JSONL/CSV/TSV; cada incremento produce IR completo o diagnóstico tipado, sin módulos vacíos ni segundo pipeline.
4. **[x] 11.4 — Integración.** Registrar capacidades lazily, añadir opciones `extraction` solo para formatos activados, preservar el digest efectivo de configuraciones anteriores y los esquemas/manifiestos históricos. Reutilizar exportadores TXT/Markdown y `verify_run`.
5. **[x] 11.5 — Documentar y verificar.** Documentar alcance por formato, limitaciones y decisiones de uso; actualizar `AGENTS.md` cuando exista código, no por el plan.

## Pruebas y aceptación

- ODT sintético con párrafo, tabla, lista, nota y nombres de miembros fuera de orden conserva lectura y procedencia. ZIP con path traversal, cuota excedida, miembro faltante y XML hostil se rechaza sin efectos fuera del proceso.
- FB2 con título, secciones y notas conserva orden; XML genérico sin perfil y campo no seleccionado no entran en vista. JSON/CSV prueban comillas, Unicode, saltos, nulos, encabezados, selección y errores de esquema sin concatenación arbitraria.
- Para cada formato anunciado: fixture aceptado, fixture malformado, snapshot roundtrip, vistas TXT/Markdown, permisos denegados, split nulo, `verify_run`, import ligero y ausencia de red/OCR/modelos.
- Ejecutar `unittest discover -s tests/data` con Python 3.13, `uv lock --check --offline` si cambia el lock y `git diff --check`. El test global de Constitution puede ser una comprobación posterior; no bloquear la verificación enfocada por una prueba ajena lenta.

## Riesgos y decisiones abiertas

La sintaxis pública del perfil de campos, el tratamiento de filas como un documento o varios y el alcance inicial de XML requieren decisión explícita antes de fijar la API. La política de notas, cambios y objetos ODT/FB2 debe preferir diagnóstico a texto inventado. RTF y dependencias extra son opcionales; verificar licencia, versión y compatibilidad antes de añadirlas. No extender las capacidades publicadas por inferencia desde el README.

## Evidencia de ejecución (CORPUS-11)

Implementado en `feat/corpus-pipeline` sin commit ni push, sin tocar `plans/corpus-12-pdf-basico-cobertura-sin-ocr.md`:

- **Contrato y archivos:** `mason/data/extractors/odt.py` (`OdtExtractor`), `mason/data/extractors/xml.py` (`Fb2Extractor`, `XmlExtractor`), `mason/data/extractors/records.py` (`RecordsExtractor`), `mason/data/extractors/archive.py` (`parse_xml_bytes` con XInclude/DTD/entidades prohibidos), `mason/data/ingestion/scanner.py` (extensiones, firmas JSON/JSONL, raíz FB2, UTF-8 estricto para estructurados, preflight ODT/XML), `mason/data/config.py` (`RecordsExtractionConfig`, `XmlFieldConfig`, `XmlExtractionConfig`, formatos opt-in y digest históricos), `mason/data/pipelines/txt.py` (registro/dispatch de formatos y manifiestos), `mason/data/extractors/__init__.py`, `mason/data/__init__.py` y `mason/data/reports/manifests.py`. Documentación en `docs/data/odt-xml-records.md`, actualizaciones en `docs/data/{pipeline-txt,ingestion,document-ir}.md` y `AGENTS.md`.
- **Decisión de contrato:** un documento por archivo para JSON/JSONL/CSV/TSV con bloques `record_field` protegidos y localizador 1-based por registro/campo; XML con campos `xml_field`, perfil `fields-1`, raíz opcional y campos locales explícitos sin XPath; FB2 con perfil `fb2-1`; ODT con `odt-1`. La sintaxis pública nueva es aditiva y opt-in; alterar el modelo de filas o la sintaxis de perfiles compartidos sigue siendo una decisión del mantenedor.
- **RTF:** no anunciado en `ALLOWED_EXTRACTION_FORMATS`; no se añadió dependencia. `formats: ["rtf"]` falla con `CONFIG_INVALID` y un `.rtf` textual se rechaza en pipeline con `UNSUPPORTED_FORMAT`; motivo y evaluación en `docs/data/odt-xml-records.md`.
- **Pruebas:** `tests/data/test_odt.py` (5 pruebas) y `tests/data/test_xml_records.py` (14 pruebas): ODT con título/párrafo/lista/tabla/nota/miembro fuera de orden, seguridad ZIP/XML/macros/límites; FB2 con orden/secciones/notas; XML con campos seleccionados y no seleccionados fuera; JSON/JSONL/CSV/TSV con comillas, Unicode, saltos, nulos, cabeceras, selección, errores de esquema y límites; ingesta/extensiones/UTF-8; pipeline multi-formato con permisos, split nulo, snapshots, vistas TXT/Markdown, `verify_run`, import ligero y RTF no soportado.
- **Verificación:** Python 3.13.12 `unittest discover -s tests/data -v` → **106 pruebas OK** (87 previas + 19 nuevas); `uv lock --check --offline` OK; `git diff --check` OK; import de `mason.data` sin `torch`, `transformers`, `peft`, `yaml`, `markdown_it`, `lxml`, `mason.cli` ni `mason.constitution`. No se ejecutó la suite Constitution, OCR, red ni modelos.
- **Límites/decisiones pendientes:** JSON solo campos superiores (sin anidamiento), CSV/TSV con cabecera obligatoria, un documento por archivo (sin documento por fila), XML por nombres locales sin XPath ni namespaces explícitos, FB2/ODT sin maquetación/medios/ecuaciones, RTF no soportado. La sintaxis de perfiles y el tratamiento de filas siguen sujetos a revisión explícita antes de fijar API compartida.
