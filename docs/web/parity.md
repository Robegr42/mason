# CAI-26: matriz inicial de paridad web local

Inventario congelado sobre `main` en `1760ef8` (CAI-25 integrado), 2026-12-29. Se verificó el árbol de comandos Typer y las funciones públicas de módulos de aplicación, omitiendo helpers privados y funciones que exigen una conexión SQLite interna. La web presenta los comandos como formularios y las operaciones de servicios/repositorio en un banco de trabajo avanzado con parámetros JSON y conversión de records canónicos. No se inventan endpoints de dominio nuevos.

| Área | Entradas operativas verificadas | Vista web prevista | Estado web actual |
|---|---:|---|---|
| CLI Mason y constitución | 44 comandos hoja al congelar; CAI-26 añade `web` | Formularios de comando con salida/trabajo local | 42 ejecutables; `export` es stub, `web` no inicia servidores anidados y `review guide` requiere terminal interactiva (las acciones de revisión siguen disponibles) |
| Repositorio constitucional | 124 métodos públicos; `close` es ciclo de vida | Inventario interno, sin acción HTTP | 123 métodos bloqueados: las llamadas directas omitirían controles de aplicación |
| Fuentes | 5 funciones de aplicación | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Extracción | 11 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Normalización | 3 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Grafo | 10 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Conflictos | 7 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Gobernanza | 8 funciones; cola CLI propia | Revisión dedicada y banco de trabajo | Lectura dedicada CAI-25 y operaciones registradas |
| Síntesis | 4 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Releases | 13 funciones; CLI de ratificación | Formularios y banco de trabajo | Comandos y servicios registrados |
| Preferencias | 8 funciones; CLI propia | Formularios y banco de trabajo | Comandos y servicios registrados |
| ICAI | 11 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| GCAI | 10 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Aprendizaje activo | 9 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Evaluación | 50 funciones | Banco de trabajo de servicios | Registradas; gates existentes siguen en los servicios |
| Inferencia | 12 funciones | Banco de trabajo de servicios | Registradas; adaptadores locales explícitos |
| Datos de entrenamiento | 13 funciones; CLI propia | Formularios y banco de trabajo | Comandos y servicios registrados |
| Formalización | 5 funciones | Banco de trabajo de servicios | Registradas; sujetas al contrato del servicio |
| Módulos e idiomas | 25 funciones; CLI propia | Formularios y banco de trabajo | Comandos y servicios registrados |
| `mason.data` | Contratos DocumentIR y registro, sin pipeline operativo general en este checkout | Información de estado | Sin operación que simular |

## Cambios posteriores al inventario

`Conversar` usa las rutas de sesión propias de Mason. La búsqueda incluye el identificador de cada servicio. Se comprobaron los contratos de `review_dataset` y una evaluación de desarrollo con contador de prueba estricto a través del ejecutor web. Los recuentos anteriores miden registro, sin garantizar la ejecución de todas las combinaciones.

**Criterio:** un flujo es operable cuando su comando o función de aplicación se puede seleccionar, sus parámetros son suministrables y el resultado o error de dominio se devuelve sin saltar el servicio existente. El banco avanzado no reemplaza las vistas guiadas para revisión; permite ejercer contratos todavía sin CLI. Un catálogo amplio no demuestra que cada operación compleja tenga un formulario semántico ni que cada combinación de parámetros se haya probado. Las clases de modelos, validadores, funciones privadas y `close` no son flujos de usuario. Las rutas de corpus de otro worktree no entran hasta integrarse.

La matriz se regenera y verifica en pruebas contra el catálogo real. El bloqueo de métodos internos del repositorio es una frontera de seguridad, no una excepción a un flujo de aplicación. El servidor no autoejecuta modelos ni descarga pesos al abrir la web. En Operaciones, `chat` y `merge` requieren rutas locales. Los perfiles de API están disponibles en Conversar y en la CLI de chat.
