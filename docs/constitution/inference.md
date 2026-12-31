# Inferencia constitucional (CAI-19)

El paquete `mason.constitution.inference` contiene compilación de prompts, selección por release, modelo objetivo falso y adaptador local opt-in, y un runner de evaluación con Reflect. La evaluación usa resultados auditables; la validación con modelos y datos reales queda pendiente.

El runner valida la release, el protocolo, los splits y los digests; la verificación automatizada solo abre fixtures sintéticos. La huella `inference_setup_sha256` del protocolo debe coincidir con la configuración efectiva antes de abrir test. Los contadores heurísticos solo sirven para previsualización; la ejecución exige un contador declarado exacto o una cota garantizada, asociado a la plantilla de chat. El contador por bytes incluido es heurístico.

Las llamadas remotas de modelo objetivo están denegadas. El máximo monetario estricto se rechaza antes de ejecutar porque aún no existe reserva de coste verificable; las métricas de uso conocido no son una garantía de límite previo. El manifiesto raíz de RunStore registra el estado, uso y digest del EvalRun. La apertura de test y su vínculo se guardan en la misma transacción. Si se interrumpe un run sin resultado final, se rechaza su ejecución automática; si existe el resultado final, se reconcilia el manifiesto. Los mensajes de herramienta no están admitidos por el adaptador local porque su transformación alteraría el conteo previo. La exactitud del contador inyectado y su correspondencia con la plantilla local son responsabilidad del integrador. El adaptador local no se verificó con pesos reales. Los resultados fake no prueban eficacia ni autoridad normativa.


CAI-24 añade `PromptProjection` opcional a `compile_prompt`/`compile_release_prompt` y `select_prompt_revisions` para proyectar por módulo (metadato `module_id` en vistas de composición), aplicar overrides de variantes idiomáticas revisadas y conservar diagnósticos explícitos de variante/fallback sin modificar el IR ni los prompts históricos. Ver `docs/constitution/modules.md`.

## Plantilla 1.1

El sistema incluye el ámbito de las revisiones y las relaciones aplicables con dirección, alcance y condición. Una relación activa de conflicto sin resolver bloquea la compilación. El presupuesto se comprueba sobre el texto completo. La huella de preparación de test incluye la plantilla del compilador. Conservar los resultados previos y volver a congelar los protocolos que se quieran ejecutar bajo esta versión, respetando las exposiciones registradas.

`inference.budget.local_counter(model_path, descriptor)` carga el tokenizador local del objetivo y usa el mismo renderizado de CAI-19. La plantilla debe conservar el sistema literal y aportar sus propios tokens especiales. `synthetic_counter` reproduce la convención de palabras del objetivo simulado.
