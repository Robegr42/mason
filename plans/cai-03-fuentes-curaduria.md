# CAI-03 — Fuentes, puente de curaduría y evidencias

**Estado:** implementado con límites; adaptador real de `DocumentIR` pendiente. Véase `docs/constitution/sources.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §4 y §17; `CORPUS_PIPELINE_SPEC.md` §3.3 y §12.2; ADR-0001

**Dependencias:** CAI-01 y CAI-02 completados; aplicar ADR-0002 y `docs/constitution/persistence.md`

**Resultado:** ingreso de fuentes textuales autorizadas y verificación de `EvidenceSpan` contra una revisión documental exacta, con diagnósticos e inventario de cobertura.

## Objetivo

Conectar las fuentes comunes de `mason.contracts` y el repositorio constitucional con un puerto de lectura de documentos curados. Aceptar texto UTF-8 explícitamente autorizado mientras `mason.data` no exista, y definir un adaptador que pueda consumir el futuro `DocumentIR` sin crear un segundo extractor. Mantener separados permiso por finalidad, calidad de extracción y autoridad normativa.

## Frontera actual y decisión al iniciar

`mason.data` y `DocumentIR` aún no están implementados. CAI-03 debe entregar un puerto de lectura funcional y probarlo con un fixture que reproduzca bloques, revisión, página y locator; no presentar ese fixture como pipeline documental de producción. Cuando exista Data Curation, añadir un adaptador concreto y pruebas contractuales contra su API real. Para PDF, DOCX y otros formatos sin servicio de curaduría, emitir `CURATION_ADAPTER_REQUIRED`; no improvisar parsers ni OCR.

## Impacto arquitectónico y archivos previstos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/sources/ports.py` | Puerto de revisión/bloques/contexto con referencias exactas y resultados tipados. |
| Crear | `mason/constitution/sources/registration.py` | Registro de fuente, inventario y política de aceptación según permiso/estado. |
| Crear | `mason/constitution/sources/evidence.py` | Resolución y verificación de spans; diagnósticos por hash, offset, cobertura y acceso. |
| Crear | `mason/constitution/sources/text.py` | Entrada UTF-8 local autorizada, con bloques y revisión deterministas; sin parser de formatos complejos. |
| Crear cuando exista API real | `mason/constitution/sources/data_adapter.py` | Adaptador del `DocumentIR` de `mason.data`, sin importar `mason.data` desde el núcleo. |
| Crear | `tests/constitution/test_sources.py` y fixture documental | Casos positivos, parciales, acceso negado y cambios de revisión. |
| Actualizar al ejecutar | Documentación del bridge, `implementation-status.md` y este plan | Contrato, cobertura, diagnósticos y límites reales. |

Evitar ampliar `mason.contracts` salvo que un campo indispensable no pueda expresarse en su schema v1; cualquier cambio de schema requiere versión y migración explícitas.

## Contrato y pasos de ejecución

1. Tomar como entradas `SourceRecord`, `DocumentRevision`, `EvidenceSpan` y `SourcePermission` existentes. Definir un puerto que permita obtener revisión exacta, recorrer bloques hoja ordenados y recuperar texto/contexto con página, sección y locator; preservar el límite entre bloque padre e hijos para no duplicar texto.
2. Definir registro de fuente por proyecto y finalidad `constitutional_sources`: `allowed` explícito para uso; `denied`, `unknown` o `review_required` bloquean incorporación automática. `allow_remote_processing` permanece separado y en falso por defecto. No asignar autoridad normativa por superar esta verificación; registrar `unclassified` o referencia de decisión humana cuando se diseñe esa capa.
3. Implementar entrada de TXT/Markdown UTF-8 ya validado y autorizado, con hash de bytes originales, revisión derivada estable, bloques y localizadores sin inventar páginas. Preservar originales y registrar cobertura; no traducir ni reescribir contenido normativo.
4. Implementar verificación de `EvidenceSpan`: comprobar proyecto/fuente/revisión/hash derivado, `block_id`, offsets de puntos de código Unicode (base 0, fin exclusivo), extracto exacto y su SHA-256. Si falta revisión, permiso, bloque o texto, devolver códigos explícitos como `SOURCE_REVISION_UNAVAILABLE`, `SOURCE_ACCESS_DENIED`, `SOURCE_SPAN_MISMATCH` y `PARTIAL_SOURCE`; jamás desplazar offsets hacia texto parecido.
5. Materializar un inventario por fuente y bloque con estados completo/parcial/sin texto/no autorizado, páginas o recursos inspeccionados cuando existan, y diagnósticos. Documento parcial relevante o de procedencia ambigua se registra para revisión; no se declara totalmente leído ni se incorpora automáticamente como evidencia completa.
6. Guardar `SourceRecord`, `DocumentRevision` y `EvidenceSpan` con el puerto `ConstitutionRepository` de CAI-02. Para un registro que deba confirmarse unido, usar `commit(project_id, EntityBatch(...), expected_revision=...)` o digest esperado; los atajos `append_source`, `append_document_revision` y `append_evidence_span` sirven para adiciones independientes. Las revisiones documentales y spans heredan `project_id` del commit/consulta porque el contrato v1 no lo contiene. No crear otra base ni escribir directamente en las tablas SQLite desde el bridge. Un cambio de normalización o de permisos crea revisión/evento e invalida usos nuevos de spans afectados; las referencias históricas resuelven exactamente si retención y acceso lo permiten, o fallan explícitamente.
7. Probar el puerto con un fixture `DocumentIR` sintético que incluya heading, párrafo, definición, excepción, tabla, bloque sin texto, página y locator. Cuando `mason.data` esté disponible, implementar y comprobar el adaptador real como seguimiento de integración, sin cambiar el contrato constitucional.

## Pruebas y aceptación

- Fixture documental conserva texto exacto, orden, bloque, página y locator; un span Unicode con caracteres multibyte resuelve por puntos de código, no bytes.
- Un span válido devuelve el extracto exacto; hash, revisión, bloque u offsets cambiados fallan. No se reancla contra una revisión nueva ni contra Markdown serializado.
- Fuente con permiso `unknown`/`denied`/`review_required`, sin texto o parcial crítica no produce evidencia aceptada automáticamente. Permiso local no autoriza transmisión remota.
- Duplicados preservan identidades, revisiones y permisos distintos; un corpus de entrenamiento deduplicado no sustituye el registro documental.
- TXT/Markdown autorizado funciona offline; PDF u otro formato que requiere curaduría informa `CURATION_ADAPTER_REQUIRED`. Ninguna ruta ejecuta OCR o llama a modelos.
- Registro y lectura respetan el aislamiento por proyecto de CAI-02; un CAS obsoleto produce `STALE_REVISION` sin fuente/revisión/span parcial. Ejecutar `unittest` con Python 3.13 y la suite acumulada.

## Riesgos y límites

- El adaptador de `DocumentIR` real depende de que Data Curation publique su API. El puerto, el fixture y la entrada UTF-8 constituyen el entregable comprobable mientras tanto; documentar esa limitación en el estado del lote.
- Un excerpt consistente dentro de `EvidenceSpan` (CAI-01) aún no prueba fidelidad al documento; solo la resolución de CAI-03 puede marcarlo verificado.
- La taxonomía y precedencia de autoridad, revisión humana de fuentes y ratificación quedan para la política y lotes posteriores. No usar `SourcePermission` como autoridad.
- Retención/privacidad pueden impedir resolver una revisión histórica; reportar ausencia o acceso denegado, sin fabricar texto ni degradar silenciosamente la verificación.

## Criterio de terminado

Una fuente UTF-8 autorizada y un fixture documental pueden registrarse y producir spans verificados, con inventario y diagnósticos reproducibles; los casos negativos bloquean aceptación. La integración con `DocumentIR` real queda señalada como pendiente mientras ese subsistema no exista.
