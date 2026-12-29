# CAI-26 — Web local con paridad de capacidades implementadas

**Estado:** tarea futura planificada por decisión del mantenedor del 2026-12-29. Se aborda después del flujo CLI de CAI-25. **Producto:** web local para una persona, con todas las capacidades operativas que estén realmente implementadas al comenzar el lote. **Multiusuario y autenticación de red:** diferidos; una selección local de actor no autentica personas.

**Fuente de verdad:** checkout, pruebas y contratos vigentes al iniciar CAI-26; `README.md` y las especificaciones describen también propuestas. El inventario inicial debe verificarse en código. CAI-25 aporta el recorrido CLI de revisión, pero la web cubre Mason en su conjunto, no solo la constitución.

## Objetivo y límite de paridad

Ofrecer desde un navegador local los flujos funcionales ya existentes de Mason: operaciones generales (`chat`, `merge` y cualquier otra que esté completa), curaduría/corpus si está integrada, y los servicios constitucionales de fuentes, extracción, evidencia, normalización, grafo, conflictos, gobernanza, síntesis, releases, preferencias, aprendizaje activo, evaluación, inferencia, datos de entrenamiento, formalización y módulos que estén implementados y sean operables. La lista es una guía de inventario, no una afirmación de que cada operación tenga hoy una API pública lista para web.

El objetivo de «todas las funcionalidades» se mide por **flujos utilizables**, incluidos los disponibles mediante servicios Python aunque todavía no tengan comando CLI; no significa un control por cada función interna. No se presentarán como disponibles los stubs o propuestas. En el checkout actual `mason export` llama a `mason/convert.py`, que termina en `NotImplemented`; quedará identificado como pendiente, no simulado en la web. Los cambios del agente de corpus se incorporan al inventario solo cuando estén integrados; CAI-26 no invade su trabajo.

## Gate de inicio

1. Congelar una matriz de paridad por flujo con: operación real, entrada/salida, estado implementado, puerto/servicio, permisos y finalidad, datos privados, mutaciones/CAS, pruebas existentes y pantalla/acción web correspondiente. Publicar la matriz para revisión del mantenedor antes de fijar rutas y dependencias. Toda exclusión de una capacidad operativa requiere una excepción explícita en esa matriz.
2. Elegir framework y estrategia de ejecución mediante ADR breve tras medir los flujos y dependencias; explicar efecto en `pyproject.toml`/`uv.lock`, importación ligera y despliegue. No introducir una segunda CLI, repositorio, sistema de autoridad, entrenador ni tracker.
3. Definir tareas largas (por ejemplo inferencia local) sobre los servicios y manifiestos de run existentes. No bloquear una petición HTTP durante un trabajo largo ni afirmar que existe una Task API antes de implementarla y verificarla.

## Contratos de la web local

- Escuchar solo en `127.0.0.1` de forma predeterminada. No ofrecer despliegue público ni en LAN bajo este contrato. El operador controla el proceso y la base; los IDs de actor siguen siendo selección local. Cualquier acceso multiusuario o remoto exige un lote y una política de identidad separados.
- La capa web llama a servicios de aplicación tipados. No consulta ni modifica SQLite directamente para eludir permisos, consentimiento, splits, CAS o ratificación. Cada mutación lleva proyecto, actor local, acción, razón/evento y revisión/digest esperados según el contrato existente; un estado obsoleto se muestra y se reabre.
- Mantener las restricciones de CAI-25: aportaciones privadas y datos de test/entrenamiento ocultos por defecto; mostrar contenido solo tras las comprobaciones vigentes de rol, finalidad y consentimiento. Las descargas y rutas locales se limitan a destinos autorizados. No cargar modelos, GPU ni pesos al iniciar el servidor.
- Proteger incluso localhost frente a peticiones de otros orígenes: validación de origen y CSRF en mutaciones, límites de tamaño, cabeceras y redacción de logs. No usar el navegador como frontera de autorización. No insertar texto de fuente/modelo como HTML ejecutable.
- Reutilizar la ratificación humana CAI-12 y la cola CAI-10. Una propuesta, voto consultivo o resultado automático no autoriza ni ratifica. CAI-26 no añade votos, quorum ni delegación.
- Interfaz navegable con teclado, etiquetas y errores comprensibles, contraste y diseño adaptable a móvil. Los pasos de revisión conservan motivo, fuentes exactas, diferencias y consecuencias antes de pedir decisión; no preseleccionan aprobación.

## Ejecución por incrementos

1. Construir y revisar la matriz de paridad; separar flujos de lectura, mutación y cómputo largo. Identificar adaptadores ausentes sin inventar capacidades.
2. Implementar fachada de aplicación y pruebas de permisos/CAS independientes del navegador. Reutilizar contratos de datos, procedencia y RunStore.
3. Añadir navegación local, inventario de proyectos y artefactos, lectura de estado, y luego cada flujo de la matriz en incrementos verticales. El progreso se muestra por capacidades verificadas, no por cantidad de pantallas.
4. Añadir flujos de mutación y trabajos largos con cancelación/diagnóstico según sus servicios reales; preservar comandos CLI como alternativa funcional.
5. Completar pruebas de paridad y accesibilidad, suite offline Python 3.13, `compileall`, lock y revisión de seguridad de rutas, origen, CSRF, descargas y contenido hostil. Documentar inicio, cierre, datos locales y límites.

## Aceptación

- La matriz final enlaza cada capacidad operativa del inventario congelado con una acción web probada o una excepción aprobada por el mantenedor. Los stubs figuran como pendientes y no se anuncian como terminados.
- Los flujos de lectura y escritura respetan las mismas políticas y resultados que CLI/servicios; una carrera CAS, falta de permiso o consentimiento retirado no pierde decisiones ni revela contenido.
- La web funciona en localhost sin proveedor remoto, descarga de pesos ni autenticación fingida. No se puede acceder desde otra interfaz de red por configuración predeterminada.
- La revisión, disenso y ratificación siguen siendo humanos y separados; los flujos se usan con teclado y mensajes de error legibles.

**Decisiones para el inicio de CAI-26:** framework/ADR, matriz exacta según el checkout de ese momento, y excepciones expresas si una capacidad operativa no cabe en la primera entrega. La necesidad de web local ya quedó decidida; multiusuario permanece fuera de alcance.
