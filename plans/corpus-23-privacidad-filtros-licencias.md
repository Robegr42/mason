# CORPUS-23 — Privacidad, filtros, licencias y retención

**Estado** · Implementado en el árbol local con exclusión, revisión explícita y simulación sin borrado.

**Base revisada** · `feat/corpus-pipeline` en `9e79d18`. `CORPUS_PIPELINE_SPEC.md` §§10.2–10.3, 12.2, 15–16 y §18, lote 23.

**Planes relacionados** · [CORPUS-20](corpus-20-perfiles-idioma-calidad.md) · [CORPUS-21](corpus-21-deduplicacion-exacta-persistente.md) · [CORPUS-25](corpus-25-ejecucion-reanudacion-reportes.md) · [CORPUS-26](corpus-26-vistas-finalidad-interoperabilidad.md)

## Objetivo y contratos existentes

Decidir qué puede procesarse, conservarse y publicarse para cada finalidad, con motivos auditables y sin divulgar el contenido detectado. `PrivacyPolicy` en `mason/data/privacy.py` reconoce correos, cabeceras de claves y ciertas asignaciones de credenciales. Admite una lista literal de licencias. `_process_entry` comprueba la licencia y evalúa las hojas extraídas y normalizadas y la vista seleccionada antes de guardar snapshots. La sección `privacy` es opcional. Las reglas actuales no cubren rutas, todos los metadatos ni almacenamiento histórico.

**Dependencias** · Puede comenzar en paralelo con 21. Definir primero qué puede retener el índice, qué artefactos puede reutilizar 25 y qué decisiones deben consultar 24 y 26. Aplicar antes de introducir datos reales en 27.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Ampliar | `mason/data/privacy.py`, `mason/data/config.py` | Reglas independientes, perfiles, acciones, precedencia, límites y versión de política. |
| Crear | `mason/data/retention.py` | Inventario de referencias, revisión y propuesta de vencimientos, con simulación sin borrado. |
| Integrar | `mason/data/pipelines/txt.py`, `mason/data/pipelines/checkpoints.py`, `mason/data/sources/store.py` | Decisiones previas a retención y exportación, incluso al restaurar caché. |
| Revisar | `mason/contracts/models.py`, `mason/data/reports/` | Mantener permisos explícitos por finalidad y motivos sin texto sensible. |
| Añadir | `tests/data/test_privacy.py`, `tests/data/test_retention.py`, `docs/data/privacy.md` | Casos ficticios, compatibilidad y límites de uso. |

## Contrato propuesto

- Separar reglas de contenido, datos personales, secretos, procedencia y licencia. Una regla puede permitir, señalar, poner en cuarentena o rechazar. Resolver múltiples coincidencias con una precedencia definida y registrar todos los motivos compatibles con la privacidad.
- Conservar la semántica de configuraciones anteriores, incluida la diferencia entre omitir `privacy` y declarar `privacy: {}`. Rechazar acciones desconocidas. Un fallo de un detector exigido impide publicar como si hubiera pasado.
- Distinguir lista permitida, revisión de licencia desconocida, rechazo y solo informe. Ninguna licencia, calidad técnica o decisión de revisión concede permisos ausentes en `SourceRecord`. Volver a comprobar autorización antes de publicar.
- Por defecto, una cuarentena conserva únicamente un recibo restringido. Una copia del texto requiere política explícita de acceso y retención. La redacción, si se habilita, crea una revisión derivada con nuevos hashes y anclajes. No reescribir originales.

## Pasos ordenados

1. Inventariar entradas y salidas de datos, incluyendo nombres de archivo, atributos, diagnósticos de herramientas, excepciones, artefactos temporales, índice y caché. Diferenciar los informes locales restringidos de los exportables. Definir identificadores opacos donde una ruta pueda revelar datos.
2. Modelar política efectiva, versión, finalidad, acción y códigos. Separar los filtros de calidad editorial de los bloqueos por permisos. Usar señales específicas y acotadas para spam, repetición y datos personales. Evitar listas genéricas de palabras.
3. Validar procedencia antes de procesar. Comprobar también texto unido entre hojas, vistas renderizadas y metadatos permitidos antes de escribir. Una copia excluida no puede reaparecer por deduplicación, reintento o cambio de vista.
4. Añadir decisiones de revisión vinculadas a una revisión y política exactas. Invalidarlas ante cambios de fuente o permiso. Generar un informe de vencimientos y dependencias compartidas antes de cualquier purga. Respetar evidencia histórica y restricciones de conservación.
5. Medir descartes y revisiones por etapa, fuente, perfil e idioma, incluyendo `und`. Evitar desgloses que identifiquen personas. Documentar falsos positivos y rutas para corregirlos.

## Pruebas y aceptación

- [ ] Con datos ficticios, probar correo dividido entre hojas, metadato sensible, nombre de ruta, licencia ausente, alias con permisos distintos y contenido técnico legítimo. Buscar las marcas de prueba en reportes, registros, archivos temporales, caché y JSONL descomprimido.
- [ ] Un detector obligatorio indisponible produce un estado explícito. La restauración de un checkpoint tras una revocación no devuelve el texto a una vista no autorizada.
- [ ] Una revisión redactada conserva linaje sin exponer coincidencias. Simular vencimiento no elimina originales ni referencias vigentes. Los conteos por acción se reconcilian con los documentos procesados.
- [ ] Ejecutar `.venv/bin/python -m unittest discover -s tests/data`, `.venv/bin/python -m unittest discover -s tests/contracts` y `git diff --check`.

## Riesgos y decisiones al implementar

El mantenedor debe definir los plazos, responsables de revisión, categorías reguladas y finalidades que admiten redacción. Hasta entonces mantener las exclusiones actuales, sin purga automática. La detección local puede fallar en ambas direcciones. No afirmar anonimización completa ni deducir derechos de uso del texto.

## Resultado del incremento

La política `local-exclusions-2` decide antes de la extracción y antes de guardar contenido. Incluye controles opcionales para correos, secretos, números de seguridad social etiquetados y repetición, acciones por regla, licencias desconocidas y restricciones por finalidad. Las decisiones de revisión se registran en configuración local de confianza. Un permiso ausente sigue bloqueando el uso. Se guardan recibos de cuarentena sin copia del contenido y se pueden resumir los motivos por etapa, formato, perfil e idioma declarado.

El alcance de retención es una simulación sobre las ejecuciones y reservas indicadas por el proyecto. No hay redacción, borrado automático, autenticación de revisores ni afirmación de cobertura completa de datos personales. Los plazos y la política jurídica siguen siendo decisiones del proyecto. Ver `docs/data/privacy.md`, `tests/data/test_privacy.py` y `tests/data/test_retention.py`.
