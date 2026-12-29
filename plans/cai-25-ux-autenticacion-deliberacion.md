# CAI-25 — Revisión y disenso local en la CLI

**Estado:** alcance decidido por el mantenedor el 2026-12-29 mediante formulario de aegis; implementación pendiente. **Interfaz elegida:** CLI existente. **Primer flujo:** cola de revisión y conflictos. **Visibilidad:** permisos actuales; aportaciones privadas y datos de test/entrenamiento ocultos por defecto. **Deliberación:** razones, objeciones y disenso sin votos. **Multiusuario:** diferido. La web local se planifica como tarea posterior en [CAI-26](cai-26-web-local-paridad-funcional.md).

**Fuentes:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §8 y §17, `docs/constitution/governance.md`, `docs/constitution/active-learning.md` y las decisiones explícitas del mantenedor. **Dependencias funcionales:** CAI-10/16 para tareas y deliberación; CAI-12 para ratificación; CAI-20 para reportes cuando se muestren. CAI-23/24 ofrecen objetivos adicionales de revisión, pero no cambian la autoridad de este lote.

## Punto de partida y objetivo

`mason constitution review` ya expone `list`, `detail`, `claim`, `defer`, `resume` y `decide` sobre la política local y SQLite/CAS. Otros comandos muestran informes, diferencias y ratificación. El operador elige un ID de actor; ese ID no autentica a una persona. No hay servidor web, sesiones ni votación. CAI-25 mejora el recorrido local de revisión y resolución de conflictos utilizando esos servicios, sin duplicar el harness ni cambiar por presentación los schemas normativos.

El resultado debe permitir entender una tarea, su evidencia, alternativas, vigencia y consecuencias antes de decidir; pausar y reanudar; registrar justificaciones y disenso existente; y ver claramente un conflicto de revisión obsoleta. Ninguna decisión de aprobación, autoridad o ratificación se preselecciona ni se infiere del silencio.

## Contrato de implementación

1. Inspeccionar las rutas reales de `governance/cli.py`, cola CAI-10, conflictos CAI-09 y deliberación CAI-16. Mantener los comandos y argumentos no interactivos existentes; cualquier recorrido guiado es opt-in y usa las mismas operaciones de aplicación.
2. Mejorar lista y detalle para mostrar estado, prioridad, objetivo/digest, política vigente, autoría disponible, motivo, fuentes/spans autorizados, opciones, conflictos/testigos y diferencias cuando el servicio pueda obtenerlos. Mostrar incertidumbre o datos faltantes en lugar de inventar evidencia.
3. Guiar `claim`, `defer`, `resume` y `decide` con actor, acción, evento, razón y revisión esperada explícitos. Una tarea histórica o un CAS fallido debe explicar qué cambió y cómo reabrirla; nunca sobrescribir el trabajo anterior. Una cancelación no emite decisión.
4. Mostrar razones, objeciones y disenso a través de `StatementInput`, `CaseDecision`, decisiones de revisión y servicios existentes según visibilidad. Si falta una operación de consulta necesaria, añadirla en el servicio autorizado antes de exponerla en CLI. No añadir votos, quorum, delegación ni consenso automático.
5. Conservar la visibilidad actual: contenido `private` solo para su autor por la API, `project` sujeto a consentimiento, y datos de test/entrenamiento solo con permiso y finalidad explícitos. La CLI no lee tablas SQLite directamente para saltarse las comprobaciones del dominio. Mostrar metadatos mínimos cuando el texto no sea visible.
6. La ratificación CAI-12 permanece separada y explícita. Una revisión, objeción o propuesta automática no crea por sí sola una release ni autoridad normativa. No añadir autenticación, servidor web o dependencia UI global en este lote.

## Archivos orientativos

- `mason/constitution/governance/cli.py`: recorrido local, presentación y diagnósticos; reutilizar comandos existentes.
- Servicios de `governance/`, `conflicts/` y, si hace falta, `active_learning/`: consultas tipadas con permisos, vigencia y CAS. Mantener importación ligera.
- `tests/constitution/`: pruebas de recorrido CLI y límites de autorización, privacidad, cancelación y concurrencia con fixtures sintéticos.
- `docs/constitution/ux.md`, `docs/constitution/implementation-status.md`, `AGENTS.md`: contrato final, límites y verificación; actualizar este plan con la entrega.

## Secuencia y aceptación

1. Inventariar el recorrido actual y fijar ejemplos sintéticos de tarea vigente, obsoleta, diferida y conflicto con objeción.
2. Implementar consultas y presentación sin alterar las reglas de autoridad; después, el recorrido guiado opt-in si mejora el flujo seleccionado.
3. Verificar que un operador puede listar, inspeccionar, reclamar, diferir/reanudar y decidir con justificación; que se ve el disenso permitido; y que cancelar, carecer de permiso o encontrar CAS obsoleto no emite decisión.
4. Comprobar que la salida no revela aportaciones privadas ni test/entrenamiento sin permiso, que la CLI funciona con teclado y errores legibles, y que los comandos actuales siguen funcionando.
5. Ejecutar pruebas enfocadas y suite offline con Python 3.13 y `ResourceWarning` como error, `compileall`, `uv lock --check --offline` y `git diff --check`. Documentar límites reales.

**Criterio de terminado:** el flujo local de revisión/conflictos es utilizable y reanudable desde la CLI, con permisos y CAS existentes, disenso visible solo cuando está autorizado y sin decisiones automáticas. CAI-26 aborda la web local por separado; colaboración multiusuario sigue pendiente de una instrucción expresa.
