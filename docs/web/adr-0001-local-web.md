# ADR 0001: servidor web local de biblioteca estándar

**Estado:** adoptado para CAI-26. **Fecha:** 2026-12-29.

## Contexto

La CLI existente ya usa Typer, pero la mayoría de los servicios constitucionales solo tienen API Python. Añadir un framework web global cambiaría la instalación de todos los usuarios y no resolvería por sí solo la paridad de operaciones. El despliegue acordado es monooperador en localhost, sin identidad de red ni multiusuario.

## Decisión

Implementar `mason web` con `ThreadingHTTPServer` de Python 3.13, ligado a `127.0.0.1`, archivos estáticos empaquetados y una fachada de operaciones explícitas. Los comandos Typer se invocan sin shell mediante un árbol de comandos verificado. Las funciones de aplicación se exponen mediante un catálogo limitado a módulos de dominio conocidos; cada ejecución crea su propio proceso y usa los puertos existentes. Los métodos públicos de `SQLiteStore` figuran en el inventario, pero **no son ejecutables desde HTTP**: la persistencia de bajo nivel no aplica por sí sola todas las reglas de visibilidad. Las operaciones lentas se representan como trabajos efímeros de transporte web; los runs constitucionales siguen registrados por sus servicios en `RunStore`, no por un segundo harness.

Los trabajos del catálogo usan rutas de modelo locales y modo offline. Las conversaciones usan Lingo con un transporte HTTP configurable mediante `httpx`. El servidor importa los modelos solo al ejecutar la acción correspondiente.

## Controles y consecuencias

Todas las peticiones se limitan a Host/Origin locales, token CSRF para la API, límites de cuerpo y salida, cabeceras de seguridad y contenido de datos insertado como texto. El navegador no recibe acceso directo a SQLite ni ejecuta código Python arbitrario: solo comandos y operaciones registrados. Las rutas nombradas de entrada/salida se mantienen bajo una raíz local elegida al iniciar el servidor. La identidad de actor sigue siendo local y se etiqueta como tal; no se afirma autenticación.

La interfaz guiada cubre navegación y revisión; el catálogo avanzado usa records JSON canónicos para operaciones complejas. La web **no verifica por sí misma que cada combinación de parámetros de los servicios sea operable**; el servicio de dominio sigue siendo la autoridad y devuelve sus errores. Los resultados de trabajos web son efímeros: reiniciar el servidor pierde su pantalla de progreso, pero no cambia los runs y artefactos persistidos por Mason.

## Extensión de conversación

La web conserva el servidor local, origen, CSP y CSRF. El cliente envía un mensaje con POST a `/api/chat` y recibe líneas JSON con inicio, fragmentos de texto y un cierre de turno o error. `/api/chat/close` libera el proceso. Un trabajador por conversación conserva Lingo y el historial fuera del proceso HTTP. El límite de dos sesiones es independiente del de trabajos puntuales. El cliente solo recibe el contenido de respuesta, uso disponible e identidades de las reglas. Lingo 2.2.1 gestiona tanto Transformers local como las API compatibles. `/api/chat/profiles` devuelve alias, destino y modelo bajo el mismo control CSRF. El servidor exige consentimiento y verifica las autorizaciones de la versión en cada turno de API. La adaptación de Playground no requiere instalar su servidor.
