# CAI-25 — Interfaz y deliberación concurrente

**Estado:** diferido por decisión del mantenedor; solo planificado. **No iniciar autenticación multiusuario hasta instrucción expresa del usuario.** La web se evalúa únicamente si el flujo local necesita una interfaz adicional.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §8, §13.3–14 y §17 (CAI-25). **Dependencias funcionales:** cola/revisión CAI-10/16, releases CAI-12 y reportes CAI-20. CAI-23/24 no son obligatorios.

## Objetivo y punto de partida

Hacer visibles y operables fuentes, revisiones, conflictos, casos, tareas, releases y reportes sin duplicar el harness. Si el mantenedor habilita colaboración real, añadir identidad verificable, autorización por proyecto, revisión concurrente y auditoría. La legitimidad de una decisión sigue siendo una política humana; una UI o un voto no ratifica por sí solo.

Hoy Mason tiene CLI Typer/Rich constitucional y servicios Python; CAI-10 selecciona un actor local sin autenticación fuerte, y SQLite/CAS protege concurrencia de datos pero no identidad de red. No hay servidor web, sesiones de usuario ni framework UI en el checkout. La política del usuario es mantener multiusuario aplazado y usar web solo si se demuestra necesaria; este plan no autoriza instalar un framework ni abrir un servicio.

## Gate de activación y decisiones previas

1. Confirmar con el mantenedor el caso de uso concreto: mejorar CLI/TUI local, web local de una persona o colaboración multiusuario. Sin esa decisión, no implementar CAI-25. Un flujo local puede resolverse ampliando las vistas Typer/Rich sin web.
2. Para multiusuario, pedir instrucción explícita y fijar un modelo de identidad, despliegue, recuperación de cuentas, roles, retención y frontera de confianza. Separar actor autenticado de seudónimo de preferencias y de autor normativo; no migrar la selección local de CAI-10 como si fuese autenticación.
3. Si se elige web, aprobar dependencia, despliegue y política de datos antes de cambiar `pyproject.toml`/lock. La interfaz usa servicios de aplicación existentes; nunca escribe SQLite directamente ni incorpora un segundo sistema de autoridad/ratificación.

## Impacto arquitectónico y contratos condicionales

- Exponer consultas y comandos de aplicación tipados para inventario, procedencia, graph/diff, tareas, decisiones, validación, ratificación, evaluación y costes. Cada mutación recibe `project_id`, actor, acción, digest/revisión esperados y devuelve diagnóstico manejable; las vistas de solo lectura aplican visibilidad/consentimiento antes de mostrar contenido.
- Una TUI/CLI extendida, si se necesita, conserva las pausas reanudables de CAI-10, muestra cambios de vigencia y conflicto antes de decidir, y solicita confirmación humana para autoridad/ratificación. No permite que un proveedor o un resultado automático pulse decisiones.
- Solo si se autoriza multiusuario: adaptar autenticación real a la política local de roles con sesiones verificadas, revocación, protección de rutas y separación por proyecto. En web, incluir CSRF, cookies seguras, límites de solicitud, redacción de logs, protección de descargas, cabeceras y revisión de dependencias. CAS resuelve carreras de escritura; el usuario ve estado obsoleto y debe reabrir la tarea, no sobrescribirla.
- Deliberación colectiva real exige consentimiento, privacidad, autoría y linaje editorial, disenso y política de quorum/delegación definida por el proyecto. Registrar cada intervención y decisión sin inferir autoridad de la mayoría. La ratificación CAI-12 sigue siendo operación separada y autorizada.
- Accesibilidad: navegación por teclado, etiquetas, errores comprensibles, contraste y soporte móvil si hay web. Ninguna pantalla debe exponer fuentes privadas o datos test/entrenamiento por defecto.

## Operaciones de archivos previstas, solo tras el gate

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Actualizar | `mason/constitution/governance/cli.py` y servicios existentes | Vistas/acciones locales reanudables sin duplicar lógica. |
| Crear si se aprueba | `mason/constitution/ui/` o adaptador web integrado bajo `mason/` | Presentación sobre servicios tipados; framework elegido por caso de uso. |
| Crear si se aprueba multiusuario | Adaptador de identidad/política, migración y auditoría | Sesiones, roles por proyecto, revocación y eventos verificables. |
| Crear | Pruebas CLI/TUI o web de autorización, carrera y accesibilidad | Aislamiento, CAS, consentimiento y ratificación explícita. |
| Crear/actualizar | `docs/constitution/ux.md`, ADR de identidad/despliegue, `implementation-status.md`, `AGENTS.md` y este plan | Decisiones aprobadas, amenazas y verificación. |

## Pasos de ejecución condicionales

1. Revalidar necesidades y acordar alcance con el usuario. Probar tareas de revisión/ratificación/evaluación con la CLI actual y medir dónde falla la usabilidad; escoger la mínima interfaz que resuelva ese problema.
2. Extraer o consolidar servicios de aplicación con permisos y CAS; probarlos sin UI. No cambiar schemas normativos por necesidades de presentación.
3. Implementar primero el flujo local aprobado, con pruebas de estado obsoleto, cancelación, tarea diferida, visibilidad privada y reportes de solo lectura.
4. Solo tras autorización multiusuario: añadir identidad verificable, RBAC por proyecto, sesiones/revocación, auditoría y pruebas de concurrencia/aislamiento. Revisar amenazas antes de exponer red.
5. Ejecutar suite offline Python 3.13, pruebas de interfaz/accesibilidad apropiadas, `compileall`, lock y chequeos de seguridad de rutas. Documentar despliegue y límites reales.

## Pruebas y aceptación

- La interfaz aprobada permite revisar tareas y reportes sin saltar CAI-10/12; una propuesta automática no se convierte en norma ni release.
- Un cambio concurrente produce conflicto CAS visible y no pierde la decisión anterior; contenido privado/test solo se muestra al actor autorizado.
- Si se activa multiusuario, dos proyectos/usuarios no comparten datos ni permisos, se revocan sesiones y cada decisión conserva identidad/auditoría. Si no se activa, no afirmar esas garantías.
- El flujo opera con teclado y errores legibles; en web se prueban además protecciones de sesión, CSRF, rutas y descargas.

## Riesgos y decisiones pendientes

- La autenticación y la operación web son decisiones de producto y seguridad aún no autorizadas. No hay framework ni infraestructura elegidos; planificar no habilita su implementación.
- La participación visible no equivale a representatividad o legitimidad. Quorum, delegación y retención requieren política humana antes de diseñar automatismos.
- Mantener la CLI/API como ruta funcional aunque una UI opcional no esté desplegada.

**Criterio de terminado:** solo tras activación explícita, el flujo elegido funciona sobre los servicios existentes con permisos, CAS y accesibilidad; la colaboración multiusuario requiere autorización y pruebas propias.
