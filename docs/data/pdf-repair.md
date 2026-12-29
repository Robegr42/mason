# CORPUS-16: reparación estructural PDF opt-in

CORPUS-16 añade un reintento acotado para PDFs estructuralmente dañados en
`mason/data/extractors/pdf_repair.py`, integrado entre el inventario y el
`PdfExtractor` existente. La reparación ocurre sobre una copia privada
temporal, nunca sobre el archivo original, y solo se habilita con
`data_curation.extraction.pdf.repair: true`. No hay descifrado, OCR,
renderizado, red ni reparación semántica de Unicode, CMap o layout.

Sin activar la opción, los estados de inventario, diagnósticos, revisiones,
snapshots y `verify_run` de CORPUS-12 a CORPUS-15 permanecen sin cambios.

## Activación y compatibilidad

```yaml
data_curation:
  extraction:
    formats: ["pdf"]
    pdf:
      max_pages: 1000
      max_stream_bytes: 16777216
      max_output_chars: 16777216
      repair: true
```

- `repair` es un booleano; por defecto es `false`. Un valor no booleano
  produce `CONFIG_INVALID`; declarar opciones PDF sin `"pdf"` en `formats`
  sigue siendo inválido.
- Con la opción inactiva no aparece en `effective_dict()`, no cambia el
  digest de configuración y no se ejecuta reparación alguna.
- Activada, el inventario puede clasificar un archivo como `repair_pending`,
  pero **no ejecuta ninguna herramienta**. El intento ocurre únicamente en el
  pipeline después de validar `SourceRecord`, proyecto, hash, `document_id`,
  estado aceptado, formato habilitado y `SourceRecord` aplicable.
- La revisión derivada conserva `source_id`, `source_revision`,
  `source_sha256` originales y el `SourceRecord` original; no se fabrica un
  segundo registro de fuente. El digest de bytes reparados y el recibo viven
  en el diagnóstico `PDF_STRUCTURAL_REPAIR`, en la configuración de la
  revisión y en la procedencia de cada bloque.

## Elegibilidad estricta y frontera de inventario

`InventoryRequest(pdf_repair=True)` (poblado por el pipeline desde
`pdf.repair`) solo produce `InventoryEntry.state == "repair_pending"` cuando:

- el archivo tiene firma PDF reconocida y extensión/formato PDF compatible;
- `preflight_pdf` estricto falla exactamente con `DOCUMENT_CORRUPTED`;
- las cuotas de bytes, páginas, streams, tamaño total y comprobaciones de
  archivo regular/cambio durante la lectura/preflight se satisfacen;
- no es un enlace simbólico, no hubo cambio de archivo y no es un binario sin
  formato;

El estado conserva `sha256`, tamaño, `format="pdf"` y el diagnóstico original
`DOCUMENT_CORRUPTED`. Nunca pasan a `repair_pending`:

- `DOCUMENT_ENCRYPTED` (ni con contraseña ni cifrado vacío);
- `RESOURCE_LIMIT`, `DOCUMENT_TOO_LARGE`, `QUOTA_EXCEEDED` o límites de
  páginas/streams;
- `FORMAT_MISMATCH`, firma ausente o extensión incoherente;
- `FILE_CHANGED`, `FILE_UNREADABLE`, `SYMLINK_REJECTED`, `QUOTA_EXCEEDED`;
- fuentes sin `SourceRecord`, con proyecto/hash/documento inválido,
  `SourceRecord` rechazado/no disponible o formato no habilitado.

En el pipeline, la comprobación del `SourceRecord` y del hash ocurre antes del
intento; un fallo en esa frontera devuelve el rechazo histórico con el
diagnóstico original conservado y sin invocar el reparador. `pdf_repair`
repite además la comprobación estricta del original en su propia frontera:
un PDF ya válido, cifrado, no PDF o con diagnóstico inicial distinto de
`DOCUMENT_CORRUPTED` se abstiene sin lanzar ningún proceso.

## Adaptador y decisión sobre herramientas

Se evaluó el adaptador **qpdf CLI** y **pikepdf**. En este entorno no existe
el binario `qpdf` ni el módulo/rueda `pikepdf` en la caché offline. Para no
romper `uv lock --check --offline` ni añadir una dependencia no verificada, no
se modificaron `pyproject.toml` ni `uv.lock`.

- **Adaptador inicial:** `qpdf` CLI, declarado como backend opcional del
  sistema. `qpdf` es un ejecutable externo con licencia Apache-2.0 según su
  proyecto; el adaptador lo invoca con un `argv` fijo y sin shell:
  `[qpdf, "--warning-exit-0", <temp_input>, <temp_output>]`.
  El directorio de trabajo es un directorio temporal privado `0700`; nunca se
  pasa como argumento la ruta del documento original. El entorno del hijo se
  reduce a `PATH`, `LC_ALL=C` y `LANG=C`. Se registra la versión devuelta por
  `qpdf --version` (o `unknown` si la sonda acotada no la obtiene).
- **`pikepdf` diferido:** no está instalado ni disponible offline y no ofrece
  por sí mismo el aislamiento de memoria/tiempo en proceso que este lote exige
  para entradas hostiles. No se activa ni se declara dependencia hasta
  verificar versión, licencia MPL-2.0 del proyecto, carga perezosa y límites
  equivalentes. El puerto queda preparado para añadirlo más adelante en orden
  explícito, un intento por motor y documento.

`SUPPORTED_BACKENDS = ("qpdf",)` y `DEFERRED_BACKENDS = ("pikepdf",)` se
registran en `pdf_repair.limits()` y en el recibo. La ausencia de `qpdf` se
registra como `dependency_missing`, nunca se ignora silenciosamente.

## Aislamiento, cuotas y limpieza

Cada documento recibe como máximo un intento del backend activo:

- Se escribe una copia del original en un directorio temporal privado con
  `tempfile.mkdtemp(prefix="mason-pdf-repair-")` y permisos `0700`.
- El hijo se ejecuta con `start_new_session=True`, sin heredar stdio, con
  `RLIMIT_CPU` (6 s blandos/7 duros), `RLIMIT_AS` (1 GiB) y `RLIMIT_FSIZE`
  (`max_output_bytes + 1`). El padre espera hasta 8 s y ante timeout mata el
  grupo de procesos (`SIGKILL`) y espera su cierre.
- La sonda de versión usa un timeout separado de 2 s y salida acotada a
  4096 bytes; no se copian mensajes de `qpdf` ni stderr a diagnósticos o
  recibos.
- La salida se lee con `O_NOFOLLOW`, verificando archivo regular, tamaño
  máximo, tamaño estable y lectura acotada. Un archivo ausente, vacío,
  cambiado o excesivo se registra con un motivo estable y se descarta.
- El directorio temporal se elimina siempre en `finally`, incluso tras
  timeout, error de proceso, salida inválida o excepción; el recibo solo
  registra el booleano `temporary_cleaned`, nunca rutas temporales. Si la
  limpieza fallase, el resultado no se publica como reparado.
- Límites versionados en `pdf_repair.limits()`: `timeout_seconds=8.0`,
  `version_timeout_seconds=2.0`, `cpu_seconds=6`, `memory_bytes=1 GiB`,
  `max_version_output_bytes=4096`, además de `max_input_bytes`,
  `max_output_bytes` (mínimo de `extraction.max_bytes` e
  `ingestion.max_file_bytes`), `max_pages` y `max_stream_bytes` de la
  configuración PDF, todos incluidos en el recibo.

La medición local con fixtures sintéticos y un `qpdf` simulado (sin binario
real) ejecuta una reparación en decenas de milisegundos y RSS de pocos MiB
sobre el proceso de pruebas; no es una medición de `qpdf` real ni de
producción. Antes de admitir corpus hostil a gran escala con `qpdf` real debe
medirse tiempo/RSS y revisarse el aislamiento.

## Recibo, identidad y retención

El recibo es un objeto JSON canónico sin bytes PDF, rutas temporales ni texto;
su campo público `receipt_sha256` es `canonical_sha256(receipt)`. Esquema
`1.0`, política `pdf-structural-repair-1`, backend `qpdf-cli-fixed-argv-1`:

```json
{
  "schema_version": "1.0",
  "policy_version": "pdf-structural-repair-1",
  "status": "repaired",
  "reason": null,
  "backend": "qpdf",
  "backend_policy": "qpdf-cli-fixed-argv-1",
  "backend_version": "11.9.1",
  "initial_diagnostic": {"code": "DOCUMENT_CORRUPTED",
                         "message": "PDF preflight failed"},
  "original": {"sha256": "<64 hex>", "size": 887},
  "repaired": {"sha256": "<64 hex distinto>", "size": 882},
  "attempt": {"number": 1, "executed": true, "exit_code": 0,
              "process_reason": null},
  "preflight": {"state": "passed", "code": null, "pages": 2,
                "original_pages": 2},
  "temporary_cleaned": true,
  "limits": {"max_input_bytes": 16777216, "max_output_bytes": 16777216,
             "max_pages": 1000, "max_stream_bytes": 16777216,
             "timeout_seconds": 8.0, "cpu_seconds": 6,
             "memory_bytes": 1073741824}
}
```

Estados del recibo:

- `status="repaired"`: proceso exitoso, salida no vacía, firma PDF, SHA-256
  distinto del original, preflight estricto posterior correcto, mismo número
  de páginas que la sonda acotada del original y copia temporal eliminada.
- `status="abstained"` con `reason` estable: `dependency_missing`,
  `format_mismatch`, `input_not_corrupted`, `input_encrypted`,
  `input_resource_limit`, `input_too_large`, `not_eligible_initial_diagnostic`,
  `original_page_count_unavailable`, `process_failed`, `timeout`,
  `output_missing`, `output_unreadable`, `output_empty`, `output_too_large`,
  `output_changed`, `output_format_mismatch`, `unchanged_output`,
  `output_preflight_failed`, `page_count_changed`, `empty_output`,
  `temporary_io_failed`, `temporary_cleanup_failed`, `input_preflight_failed`
  o `input_not_eligible`. Los códigos de error de preflight se copian solo si
  son códigos seguros en mayúsculas; nunca se copia texto no confiable.

La política de retención es **solo hash y recibo**: los bytes reparados se
usan en memoria durante la extracción y no se persisten. Por tanto la
verificación posterior comprueba integridad, hashes, recibo, política y
linaje, pero no promete reproducción byte a byte de la salida temporal ni
puede reconstruirla después. Un cambio de versión de `qpdf` o del entorno
puede producir otro recibo/hash y por tanto otra revisión.

## Revalidación, reingreso y procedencia

1. `repair_pdf` valida el original de forma estricta, hace la sonda de
   páginas con límites de `pypdf` (solo para relación de páginas; si la
   reconstrucción de xref falla, intenta un conteo acotado de objetos
   `/Type /Page` fuera de streams y se abstiene si tampoco lo obtiene),
   ejecuta un único intento y valida la salida con firma, `preflight_pdf`
   estricto, cifrado, páginas, streams y límites de tamaño.
2. El pipeline crea `DerivedSource(original_source, repaired_bytes,
   derivation)`; `derivation` contiene el recibo y su digest. El `SourceRecord`
   y el `Source` originales no se sustituyen. `dispatch` solo acepta
   `DerivedSource` para una entrada `repair_pending`, valida el linaje y
   entrega los bytes reparados al `PdfExtractor` existente.
3. `PdfExtractor` vuelve a validar `kind="pdf_repair"`, digest del recibo,
   hash de bytes reparados, hash original, firma, cifrado, páginas y límites
   con su propio parser estricto. Solo entonces extrae. Fallback CORPUS-13,
   diagnóstico CORPUS-14 y recuperación CORPUS-15 operan sobre los bytes
   realmente usados (la copia reparada), sin mezclar fragmentos ni reclamar
   fidelidad semántica.
4. Si la extracción produce documento:
   - `DocumentRevision.source_sha256` sigue siendo el SHA-256 original;
   - `DocumentRevision.config_sha256` incluye `source_repair` con la política,
     el `receipt_sha256` y el recibo completo;
   - cada bloque (página de texto o página parcial) añade
     `attributes.source_repair` y `Provenance.attributes.source_repair` con
     `schema_version`, `policy_version`, `receipt_sha256`, `backend`,
     `backend_version`, `original_sha256`, `repaired_sha256` y `repaired_size`;
   - el documento incluye el diagnóstico `PDF_STRUCTURAL_REPAIR` (INFO) con
     `details.receipt` y `details.receipt_sha256`; no incluye texto extraído
     ni bytes.
5. Si la reparación se abstiene, el pipeline devuelve rechazo
   `DOCUMENT_CORRUPTED` conservando el diagnóstico original del inventario y
   añadiendo `PDF_STRUCTURAL_REPAIR` con el recibo; no crea snapshot ni exporta
   al corpus. Si la reparación tiene éxito pero la extracción posterior falla
   o queda parcial, se conserva el recibo en los diagnósticos y siguen
   aplicándose los gates existentes (`PDF_NO_TEXT_LAYER`,
   `PARTIAL_DOCUMENT`, `allow_partial_documents`, permisos y split).
6. Una copia reparada no otorga permiso de entrenamiento, no cambia el
   `SourceRecord` ni el split; los permisos, la vista `document_ir`, las vistas
   TXT/Markdown y `verify_run` siguen sus contratos.

`verify_document_ir_manifest` y `verify_run` validan el recibo y el linaje:
esquema, política, hashes, digest canónico, estados, límites, preflight y
relación `original.sha256 == snapshot.source_sha256`; en snapshots con
reparación exigen diagnóstico único `PDF_STRUCTURAL_REPAIR` y que cada bloque
tenga procedencia `source_repair` idéntica. En reportes verifican los recibos
de entradas `repair_pending`/con diagnóstico de reparación, incluido el estado
`repaired` cuando existe snapshot, y comparan el recibo del reporte con el
snapshot. Un recibo ausente en un snapshot reparado, un digest alterado o una
procedencia divergente hacen fallar `verify_run`.

## Límites y decisiones abiertas

- No se repara cifrado, contraseñas ni permisos; no se descifra ni se usa
  `--decrypt` o equivalentes. Tampoco se ejecuta OCR, renderizado, red,
  modelos ni reparación semántica de Unicode/CMap/layout.
- Solo hay un motor activo (`qpdf` CLI) y un intento por documento. `pikepdf`
  queda diferido; añadirlo exige dependencia opcional sincronizada en
  `pyproject.toml`/`uv.lock`, licencia/versión verificadas y límites de
  memoria/tiempo equivalentes.
- La relación con el original se limita a copia privada derivada, hashes,
  firma, preflight estricto, mismo número de páginas y límites. Si la sonda
  acotada no puede establecer el número de páginas originales, se abstiene
  (`original_page_count_unavailable`). No se afirma que una reparación
  preserve texto, orden de lectura, mapas de fuentes o semántica.
- Los bytes reparados no se retienen; la reproducibilidad byte a byte no está
  garantizada entre versiones de `qpdf` o entornos. El recibo registra la
  versión observada.
- No hay corpus PDF humano etiquetado para calibrar umbrales; el gate de
  parcialidad y permisos existente sigue siendo binario y conservador.

## Pruebas y verificación

`tests/data/test_pdf_repair.py` usa fixtures sintéticos y un `qpdf` ejecutable
simulado en un directorio temporal propio; cubre:

- inventario `repair_pending` sin ejecutar reparación, conservando hash,
  tamaño y diagnóstico; rechazo de cifrado, firma/formato incorrecto, symlink,
  cuotas de páginas/bytes y opción inactiva;
- reparación opt-in completa con `qpdf` simulado: salida validada por
  preflight estricto, extracción, snapshot, vistas, JSONL de entrenamiento,
  `verify_run`, hashes originales/reparados, recibo sin texto/bytes, limpieza
  de temporales y original sin modificar;
- dependencia ausente, proceso con salida no nula, timeout con muerte de
  grupo, agotamiento de memoria, salida ausente, inválida, igual al original,
  excesiva y cambio de número de páginas; todos con recibo `abstained` y
  limpieza;
- rechazo previo de `SourceRecord` ausente/rechazado/hash incorrecto sin
  invocar el reparador; permiso de entrenamiento no concedido por reparar;
  revalidación de elegibilidad en la frontera; validador de recibo/linaje
  contra manipulaciones; `dispatch` rechaza un `Source` plano para
  `repair_pending`;
- integración con diagnóstico/recuperación de caracteres sobre los bytes
  reparados, procedencia doble `source_repair`/`recovery`, configuración,
  digest, import ligero sin `pypdf`/`pikepdf` y límites versionados.

Comando de verificación (Python 3.13):

```bash
.venv/bin/python -m unittest discover -s tests/data -v
```

Resultado tras CORPUS-16: **152 pruebas OK** (146 previas + 6 nuevas de
reparación). También se comprueban `uv lock --check --offline`,
`git diff --check` y la importación ligera de `mason.data` y
`mason.data.extractors.pdf_repair` sin cargar `pypdf` ni `pikepdf`. No se
ejecutaron OCR, renderizado, red, binarios `qpdf` reales ni PDFs externos.
