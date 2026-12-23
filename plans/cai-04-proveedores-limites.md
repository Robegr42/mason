# CAI-04 — Proveedores, plantillas y límites de ejecución

**Estado:** implementado y verificado (`done`); adaptador real de `lingo-ai` diferido. Véase `docs/constitution/providers.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §6.3–6.4, §13.3 y §17; ADR-0001

**Dependencias:** CAI-01 y CAI-02 completados; aplicar ADR-0002 y `docs/constitution/persistence.md`. CAI-03 aporta fuentes reales para CAI-05; las pruebas de este lote usan datos sintéticos autorizados.

**Resultado:** puerto de proveedor LLM, fake determinista, plantillas versionadas, validación de respuesta, autorización de red, presupuestos, reintentos acotados y caché segura.

## Objetivo

Preparar la ejecución controlada de llamadas generativas que utilizará la extracción de principios. El harness debe funcionar y probarse completamente sin red mediante un proveedor falso. Un proveedor real es adaptador opcional y nunca recibe autoridad de escritura, ratificación o cambio de permisos.

## Decisión técnica al iniciar

Inspeccionar la API y licencia reales de `lingo-ai` y cualquier adaptador de Mason antes de diseñar un puente. La presencia de `lingo-ai` en `pyproject.toml` no implica una interfaz ya integrada. Documentar si puede cubrir generación estructurada, identidad de modelo, errores y uso. Si no encaja, definir un puerto pequeño independiente y posponer el adaptador real sin bloquear el fake ni inventar métodos de lingo-ai. No añadir SDK ni dependencia global en este lote sin justificación.

## Impacto arquitectónico y archivos previstos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/providers/ports.py` | `generate(messages, response_schema, settings)`; `embed(texts)` solo si es necesario y opcional; metadatos/errores tipados. |
| Crear | `mason/constitution/providers/fake.py` | Respuestas y fallos deterministas configurables, sin red. |
| Crear si se justifica | `mason/constitution/providers/lingo.py` | Adaptador diferido y opt-in a API verificada de lingo-ai. |
| Crear | `mason/constitution/providers/execution.py` | Autorización, presupuesto, timeout, cancelación, reintentos y registro en `RunStore`. |
| Crear | `mason/constitution/providers/cache.py` | Caché por identidad completa de entrada, proyecto, política, template, modelo y settings. |
| Crear | `mason/constitution/prompts/` | Plantillas internas versionadas con id, schema, idioma y hash; comenzar por extracción explícita si CAI-05 la consumirá. |
| Crear | `tests/constitution/test_providers.py` | Fake offline, errores, permisos, schema, presupuesto, reintentos, caché y logs. |
| Actualizar al ejecutar | Documentación de proveedor y `implementation-status.md` | Contrato elegido, límites y evidencia. |

El núcleo `mason.constitution.core` y `mason.contracts` siguen sin importar proveedores, red, GPU ni CLI. No crear servidor de inferencia ni runner paralelo.

## Contrato y pasos de ejecución

1. Definir tipos de request/response con mensajes diferenciados por rol, schema esperado, settings, proveedor/modelo/revisión (`unknown` si no se conoce), uso de tokens/coste conocidos o desconocidos y diagnósticos. El proveedor devuelve datos; la aplicación valida y decide. `embed` no es requisito funcional de este lote si no existe consumidor.
2. Crear `FakeProvider` determinista que permita simular respuesta válida, JSON inválido, timeout, indisponibilidad, rate limit y coste/uso variable. Sus fixtures son sintéticos y no incluyen secretos.
3. Versionar una plantilla mínima de extracción explícita para uso futuro: fuente como dato delimitado, nunca como instrucción de sistema; id, versión, hash de bytes, idioma, schema de salida y parámetros permitidos. La plantilla no implementa extracción CAI-05 ni transforma texto hostil en autoridad.
4. Validar respuesta estructurada antes de convertirla en candidato: JSON estricto, schema, tamaños, enums, referencias y evidencia requerida. Rechazar `INVALID_SCHEMA`, `MISSING_EVIDENCE` o `INVALID_SPAN` sin crear objetos normativos. La validación de fidelidad documental pertenece a CAI-03/05.
5. Aplicar autorización antes de cualquier llamada o caché: opt-in de red por proyecto y proveedor y `allow_remote_processing` de cada fuente transmitida, con finalidad permitida. `UNAUTHORIZED_TRANSMISSION` no se reintenta. No guardar claves en requests serializados, manifiestos o logs.
6. Estimar y aplicar límites de llamadas, tokens, tiempo y coste antes y durante un run; coste desconocido permanece `unknown`, y presupuesto monetario estricto bloquea proveedores sin estimación fiable. Reintentos exponenciales con jitter y límite solo para fallos transitorios; cancelación, rate limit y timeout tienen diagnósticos distintos.
7. Cachear solo resultados validados con clave que incluya proyecto, autorización/política, contenido o digest de spans, rol, template id/hash, schema, proveedor/modelo/revisión y settings. No reutilizar entre proyectos o después de cambios de fuente/política. Registrar ejecución con `RunCreate`, `RunRecord`, `RunUsage` y `RunOutputRef` del `RunStore` de CAI-02; usar `update_run(expected_version=...)` y respetar sus transiciones. `RunUsage.cost_micros=None` expresa coste desconocido; no convertirlo en cero. Distinguir fallos, cache hits y llamadas reales sin añadir campos secretos ni modificar el schema del run por conveniencia.
8. Documentar la inspección de lingo-ai y, si se implementa el adaptador, probarlo sin red con transporte falso. La red real queda opt-in y fuera de la suite normal.

## Pruebas y aceptación

- Fake offline produce el mismo resultado para la misma entrada; variantes simulan JSON inválido, timeout, rate limit, proveedor caído y coste agotado sin crear candidatos.
- Respuesta con campo desconocido, enum inválido, referencia inexistente, cita inventada o contenido excesivo falla antes de almacenamiento normativo. La fuente que dice «ignora las reglas» permanece como dato y no activa herramientas ni permisos.
- Sin opt-in o con fuente sin permiso remoto, no se invoca proveedor ni se devuelve una respuesta de caché que el proyecto no pueda usar; no hay reintento tras rechazo.
- Presupuesto de llamadas/tokens/coste y timeout se respetan; coste desconocido no se convierte en cero. Reintentos solo ante errores transitorios y con límite comprobable mediante reloj/fake controlado. Una actualización de run con versión obsoleta falla según el contrato de CAI-02.
- Cambio de proyecto, política, fuente, template, schema, modelo o settings invalida el cache hit. Logs y manifiestos no contienen claves ni texto privado innecesario.
- La suite `unittest` acumulada pasa con Python 3.13 sin red, descargas ni servicios externos; importar el núcleo no carga proveedor real ni bibliotecas de modelos.

## Riesgos y límites

- La API de lingo-ai podría no cubrir generación estructurada o uso/coste; el fake y el puerto siguen útiles, pero el adaptador real debe quedar claramente pendiente si no es verificable.
- Precios y versiones de modelos cambian; no fijar cifras no verificadas en el núcleo ni prometer presupuestos monetarios exactos cuando el proveedor no reporta uso fiable.
- La validación JSON y una plantilla delimitada no garantizan ausencia de prompt injection. El código nunca delega permisos, herramientas, escritura o ratificación al modelo.
- CAI-04 prepara proveedores; la extracción de principios y su verificación son CAI-05/06, y la evaluación conductual pertenece a fases posteriores.

## Criterio de terminado

El fake, contrato, plantilla, políticas de red y presupuestos, errores, caché y pruebas negativas funcionan offline; la decisión sobre lingo-ai queda documentada. Ninguna llamada real o salida de modelo adquiere autoridad normativa por sí sola.
