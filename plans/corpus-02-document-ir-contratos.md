# CORPUS-02 — DocumentIR y contratos documentales

**Estado:** ejecutado (27 de diciembre de 2026)

**Fuente:** `CORPUS_PIPELINE_SPEC.md` §3 y §18, lote 02; `docs/data/integration-map.md`.

**Dependencia:** CORPUS-01; `mason.contracts` y su JSON canónico.

**Resultado esperado:** IR documental versionado, snapshots verificables, registro de extractores y resolución de evidencia exacta, importables sin runtime ML.

## Objetivo

Representar texto, estructura, procedencia y diagnósticos sin duplicar `SourceRecord`, permisos, `DocumentRevision` ni `EvidenceSpan`. Mantener intacto el hash especial del lector constitucional `utf8` y evitar asignar permisos o autoridad por extracción.

## Impacto arquitectónico y operaciones de archivos

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Crear | `mason/data/document.py`, `mason/data/__init__.py` | Document, Block, Provenance, Diagnostic, Source, estados, validación, digests y snapshots. |
| Crear | `mason/data/registry.py` | Puerto/registro de extractores, extractor falso y diagnósticos de capacidad. |
| Crear | `mason/data/evidence.py` | Resolver span contra revisión, bloque, permisos y texto exactos. |
| Crear | `tests/data/test_document_ir.py`, `docs/data/document-ir.md` | Fixtures, regresión documental y contrato público. |

`mason.data` depende de `mason.contracts`, no de Constitution ni de la CLI. El test de interoperabilidad puede adaptar un fixture en memoria al puente constitucional; no crea un `DocumentReader` de producción.

## Pasos de ejecución

1. **02.1 — Modelos.** Definir Document, Block, Provenance, Diagnostic y resultado tipado; preservar hojas, orden, hijos, parcialidad, atributos y localizadores.
2. **02.2 — Invariantes.** Validar IDs únicos, árbol sin ciclos, texto de padre frente a hijos, Unicode serializable, procedencia y digest derivado. `stable_block_id` usa localizador estable aportado por el extractor.
3. **02.3 — Snapshots.** Reutilizar JSON canónico; distinguir `source_sha256`, `derived_sha256` sobre hojas ordenadas y `snapshot_sha256` sobre el IR completo. Versionar lectura 1.0/1.1 y rechazar alteraciones o versiones desconocidas.
4. **02.4 — Registro.** Exigir nombre, versión y formato explícitos; devolver `EXTRACTOR_UNAVAILABLE` o `DEPENDENCY_MISSING` cuando proceda. Probar con extractor falso, sin parser real.
5. **02.5 — Evidencia.** Comprobar identidad, proyecto, permisos por finalidad, revisión, bloque hoja, offsets Unicode, excerpt, hash y localizadores. Denegar procedencia adicional cuya autorización no se pueda verificar.
6. **02.6 — Pruebas y contrato.** Roundtrip de título, párrafo, tabla, bloque incierto y procedencias múltiples; corrupción, permisos, revisión obsoleta, interoperabilidad en memoria e importación ligera.

## Estrategia de pruebas y aceptación

- Snapshot leído y reescrito conserva bytes de su versión; metadatos 1.1 requieren versión 1.1 y no se interpretan como 1.0.
- Digest textual de hojas y digest estructural del snapshot tienen funciones distintas. Una revisión `utf8` histórica no se reinterpreta como DocumentIR multibloque.
- Un span con acentos y emoji se resuelve por puntos de código exactos; documento parcial, revisión distinta y permiso ausente fallan cerrados.
- Importar `mason.data` no carga `torch`, `transformers`, `peft` ni `unsloth`.
- Pruebas `unittest` enfocadas de datos en Python 3.13; evitar suite completa constitucional para este lote.

## Riesgos y decisiones abiertas

- Un snapshot íntegro no sustituye almacenamiento confiable ni una referencia de digest externa protegida.
- `resolve_span` no consulta historia de revocación ni controla carreras de permisos; cada consumidor conserva ese deber.
- El adaptador `DocumentReader` de producción, persistencia y política multifuente siguen pendientes; no confundir la prueba en memoria con integración de producción.
- No incluir scanner, TXT/PDF, YAML, JSONL, OCR ni vistas de entrenamiento en este lote.

## Criterio de terminado

Lote aceptado cuando el fixture estructurado hace roundtrip, los digests y spans se verifican, el registro fake y la ausencia de dependencia se prueban, y el núcleo es importable sin ML.

## Evidencia de ejecución

- Código en `mason/data/`, contrato y límites en `docs/data/document-ir.md`, fixtures en `tests/data/test_document_ir.py`.
- DocumentIR 1.0/1.1, atributos y detalles inmutables, coordenadas con espacio declarado, snapshots canónicos y resolución exacta implementados.
- `.venv/bin/python -m unittest tests.data.test_document_ir` → 6 pruebas OK. El puente constitucional no se modificó.
