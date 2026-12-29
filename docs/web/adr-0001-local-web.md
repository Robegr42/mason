# ADR 0001: servidor web local de biblioteca estándar

**Estado:** adoptado para CAI-26. **Fecha:** 2026-12-29.

## Contexto

La CLI existente ya usa Typer, pero la mayoría de los servicios constitucionales solo tienen API Python. Añadir un framework web global cambiaría la instalación de todos los usuarios y no resolvería por sí solo la paridad de operaciones. El despliegue acordado es monooperador en localhost, sin identidad de red ni multiusuario.

## Decisión

Implementar `mason web` con `ThreadingHTTPServer` de Python 3.13, ligado a `127.0.0.1`, archivos estáticos empaquetados y una fachada de operaciones explícitas. Los comandos Typer se invocan sin shell mediante un árbol de comandos verificado. Las funciones de aplicación se exponen mediante un catálogo limitado a módulos de dominio conocidos; cada ejecución crea su propio proceso y usa los puertos existentes. Los métodos públicos de `SQLiteStore` figuran en el inventario, pero **no son ejecutables desde HTTP**: la persistencia de bajo nivel no aplica por sí sola todas las reglas de visibilidad. Las operaciones lentas se representan como trabajos efímeros de transporte web; los runs constitucionales siguen registrados por sus servicios en `RunStore`, no por un segundo harness.

No se agregan dependencias a `pyproject.toml` ni se altera `uv.lock`. El servidor importa proveedores y modelos solo al ejecutar la acción correspondiente. Para la web, las rutas de modelos deben ser locales y el proceso de trabajo usa modo offline; no se cambia el comportamiento histórico de `mason chat` ni `mason merge` en la CLI.

## Controles y consecuencias

Todas las peticiones se limitan a Host/Origin locales, token CSRF para la API, límites de cuerpo y salida, cabeceras de seguridad y contenido de datos insertado como texto. El navegador no recibe acceso directo a SQLite ni ejecuta código Python arbitrario: solo comandos y operaciones registrados. Las rutas nombradas de entrada/salida se mantienen bajo una raíz local elegida al iniciar el servidor. La identidad de actor sigue siendo local y se etiqueta como tal; no se afirma autenticación.

La interfaz guiada cubre navegación y revisión; el catálogo avanzado usa records JSON canónicos para operaciones complejas. La web **no verifica por sí misma que cada combinación de parámetros de los servicios sea operable**; el servicio de dominio sigue siendo la autoridad y devuelve sus errores. Los resultados de trabajos web son efímeros: reiniciar el servidor pierde su pantalla de progreso, pero no cambia los runs y artefactos persistidos por Mason.
