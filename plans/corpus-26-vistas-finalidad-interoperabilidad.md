# CORPUS-26 — Vistas por finalidad e interoperabilidad documental

**Estado** · Implementación local de vistas, lectores y controles de consumo. El registro de permisos vigentes queda a cargo del proyecto.

**Base revisada** · `feat/corpus-pipeline` en `9e79d18`. `CORPUS_PIPELINE_SPEC.md` §§10.3–10.4, 12, 13.2 y 15 y §18, lote 26.

**Planes relacionados** · [CORPUS-21](corpus-21-deduplicacion-exacta-persistente.md) · [CORPUS-23](corpus-23-privacidad-filtros-licencias.md) · [CORPUS-24](corpus-24-descontaminacion-particiones-grupos.md) · [CORPUS-25](corpus-25-ejecucion-reanudacion-reportes.md)

## Objetivo y contratos existentes

Publicar vistas independientes de conocimiento y fuentes constitucionales sobre las revisiones documentales que ya produce Mason. Entregar a cada consumidor únicamente el contenido permitido y exactamente anclado.

Hoy hay manifiestos de `document_ir` y `training_corpus`. `SnapshotReader` en `mason/constitution/sources/curated.py` usa una fuente aceptada y una referencia, verifica el snapshot, exige permiso constitucional y rechaza procedencia adicional o cobertura incompleta. `resolve_span` resuelve evidencia documental. `register` y `verify_span` comprueban identidad y permisos en el repositorio constitucional. La prueba de SQLite con Unicode en `tests/data/test_curation_regressions.py` es la base de integración. No hay catálogo multifuente de estas vistas en la rama revisada.

**Dependencias** · Reutilizar los orígenes por finalidad de 21, la política de 23, los grupos y exclusiones de 24 y la publicación verificable de 25. Diseñar contratos y pruebas de lectura desde ahora. Contrastar `MASON_CONSTITUTIONAL_AI_SPEC.md` §§4 y 14 con el código de la rama antes de fijar una API compartida.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Crear | `mason/data/views.py`, `mason/data/reports/view_manifests.py` | Selección por finalidad, serialización estricta, lectura y verificación independiente. |
| Ampliar | `mason/data/config.py`, `mason/data/pipelines/txt.py`, `mason/data/reports/run_report.py` | Activación explícita, enlaces por hash, conteos y diagnósticos por vista. |
| Reutilizar | `mason/data/sources/store.py`, `mason/data/evidence.py`, `mason/contracts/models.py` | Identidad, spans, revisiones y permisos compartidos. |
| Adaptar | `mason/constitution/sources/curated.py`, `mason/constitution/sources/bridge.py` | Resolver varias referencias aprobadas sin cambiar el protocolo de una revisión. |
| Añadir | `tests/data/test_views.py`, `tests/constitution/test_sources.py`, `docs/data/views.md`, `docs/constitution/sources.md` | Pruebas cruzadas y ejemplos locales con consumidores de prueba. |

## Contrato propuesto

| Vista | Permiso requerido | Contenido autorizado |
|---|---|---|
| `knowledge` | `PermissionPurpose.KNOWLEDGE` | Contexto acotado con bloques, referencias, grupo y partición heredable. |
| `constitutional_sources` | `PermissionPurpose.CONSTITUTIONAL_SOURCES` | Revisión completa, procedencia autorizada y spans exactos para revisión. |
| `training_corpus` | `PermissionPurpose.TRAINING` | Registros seleccionados según los contratos existentes y sus exclusiones. |

Cada manifiesto nuevo identifica tipo, finalidad, esquema, proyecto, ejecución, política, hash del manifiesto documental, revisiones y hashes exactos, cobertura y restricciones de uso. Registrar el motivo de exclusión en un informe restringido. Una referencia de fuente no otorga acceso al resto del almacén. Mantener separados evaluación, autorización remota y autoridad normativa.

## Pasos ordenados

1. Fijar una matriz de permisos y estados por propósito. Evaluar cada fuente antes de elegir representante. Conservar las fuentes constitucionales aunque otra copia represente el texto de entrenamiento.
2. Implementar selección independiente del estado `accepted` de entrenamiento. Permitir que una ejecución sin vista de entrenamiento produzca vistas autorizadas. Rechazar referencias ambiguas, parciales o de procedencia múltiple sin autorización verificable.
3. Añadir manifiestos opcionales con versión propia. El lector valida finalidad y proyecto antes de resolver rutas. Comprobar hashes, registros de origen, revisiones, grupo y estado de autorización vigente en cada acceso.
4. Incorporar lectura de contexto por bloque e intervalo Unicode, con límites y evidencia de ubicación. Una revisión nueva no sustituye una cita histórica. Una revocación deniega lecturas futuras y obliga a revisar las vistas afectadas.
5. Probar adaptadores hacia Constitución, un consumidor sintético de prueba y un importador textual de prueba. Verificar herencia de todos los grupos y comprobar el tipo de artefacto en el consumidor final. No construir un generador o entrenador paralelo.
6. Documentar compatibilidad de manifiestos históricos, revisión humana de fuentes y seguimiento por ejecución. Evitar cambios de esquema constitucional salvo necesidad verificada y migración independiente.

## Pruebas y aceptación

- [x] Una fuente solo de entrenamiento no aparece en las otras vistas. Una fuente solo constitucional permite registrar y verificar una cita con texto Unicode, página y localizador exactos sin adquirir autoridad normativa.
- [x] Probar dos orígenes de bytes idénticos con permisos opuestos, una revisión revocada, una referencia alterada, acceso entre proyectos y un manifiesto del tipo incorrecto. La denegación no revela el texto.
- [x] Un ejemplo derivado de una fuente de prueba conserva su restricción y una mezcla incompatible no puede entrenarse. Leer un manifiesto histórico no crea autorizaciones nuevas.
- [x] Ejecutar `.venv/bin/python -m unittest discover -s tests/data`, `.venv/bin/python -m unittest tests.constitution.test_sources`, las pruebas de contratos y `git diff --check`. No usar modelos, OCR ni red.

## Riesgos y decisiones al implementar

Decidir quién resuelve permisos actuales y cómo se conserva una referencia cuando vence el acceso. Mantener rechazo conservador de procedencia múltiple hasta definir autorización conjunta. Si se integra código de otra rama, comprobar primero los contratos disponibles en el destino y adaptar únicamente los puntos necesarios.

## Resultado del incremento

Las opciones `knowledge.enabled` y `constitutional_sources.enabled` bajo `data_curation.views` publican referencias seleccionadas por separado, incluso con el corpus desactivado. El informe 1.3 enlaza los manifiestos de vista 1.0, registra conteos y fija las decisiones de grupo de CORPUS-24 mediante los manifiestos 1.2. El recibo `VIEW_ELIGIBILITY` distingue los motivos por finalidad. Si no se activan estas opciones se conservan los formatos previos. Las vistas se incorporan a la publicación verificable de CORPUS-25. No se cambió la persistencia constitucional ni se añadió un extractor o generador.

La propuesta de las especificaciones menciona una Task API y acceso declarativo a DocumentIR. El checkout permite integrar los lectores directamente en Python. `KnowledgeReader` devuelve contexto acotado y un `EvidenceSpan` con offsets Unicode y ubicación. Comprueba los padres del derivado y exige autorización adicional y selección efectiva para entrenamiento. `ManifestReader` reutiliza `SnapshotReader` y el puerto `DocumentReader`. Así se mantiene la verificación de citas, el historial de permisos y el registro CAS de fuentes sin modificar `bridge.py`.

El proyecto proporciona el registro vigente mediante una función de consulta. Una revocación impide accesos futuros sin modificar los artefactos históricos. No hay autenticación multiusuario ni retirada retroactiva del contenido ya leído. No se autorizan por inferencia fuentes de procedencia mixta, transmisiones externas o autoridad normativa. Las pruebas emplean material sintético. El consumo de una fuente de prueba y la mezcla de particiones se comprueban con el control final de linaje. La ruta aproximada opcional se documenta en [CORPUS-22](../docs/data/similarity.md).

Ver [vistas y permisos](../docs/data/views.md) y [lectura constitucional](../docs/constitution/sources.md).

### Verificación local

En Python 3.13.12 pasaron las 260 pruebas de las tres suites ejecutadas por separado. Curaduría cubrió 238 casos, contratos 16 y fuentes constitucionales 6. Se verificó el registro en SQLite de una cita Unicode de la página 2 de un PDF sintético y su rechazo ante cambios de localizador, página o autorización. Pasaron `git diff --check` y `uv lock --check --offline`. No se ejecutaron modelos, OCR ni llamadas remotas.
