# Web local de Mason (CAI-26)

La web sirve una instalación local de Mason para una sola persona. Abre una terminal en un directorio que contenga tus bases y archivos autorizados y ejecuta:

```bash
mason web --root /ruta/a/mi/espacio --port 8765 --open-browser
```

La URL es `http://127.0.0.1:8765`. El proceso termina con Ctrl+C. `--root` limita las rutas de entrada/salida de la web; las bases SQLite se eligen por nombre o ruta dentro de esa raíz. Se puede omitir `--open-browser` y abrir la URL manualmente. No se requiere cuenta ni se ofrece acceso LAN.

## Recorridos

1. En **Inicio**, indica base SQLite, proyecto y actor local. «Ver proyectos autorizados» muestra proyectos con política local que asigna algún rol a ese actor. Una base nueva puede aún no contener proyectos.
2. En **Revisión**, consulta la cola y abre una tarea. La vista reutiliza CAI-25: política, autoría, vigencia, evidencia, aportaciones, disenso, decisiones y diferencias. El contenido de evaluación y entrenamiento se oculta por defecto; elegir una finalidad explícita no omite los permisos ni abre test.
3. En **Operaciones**, busca un comando Mason o un servicio constitucional. Los comandos tienen campos etiquetados. Los servicios avanzados aceptan un objeto JSON con los nombres de parámetros que muestra la pantalla. La confirmación es obligatoria antes de ejecutar.
4. En **Trabajos**, consulta estado y salida, o cancela un proceso en curso. La pantalla conserva hasta 30 trabajos terminados mientras vive el servidor. Los runs y artefactos del dominio permanecen en sus almacenes habituales.

El editor avanzado acepta `{"$record":{...}}` para un record canónico, `{"$class":"mason.constitution.….Clase","value":{...}}` para dataclasses/enum permitidos y `{"$tuple":[...]}` para tuplas. También hay adaptadores deterministas `$fake_provider`, `$fake_target`, `$token_counter` y `$reader`. Las operaciones que requieren estructuras complejas conservan las validaciones y errores de sus servicios Python. Los métodos directos del repositorio SQLite figuran como inventario y no se ejecutan desde HTTP.

## Límites

- Los IDs de actor son selección local; no autentican personas. Controla quién puede usar este proceso y leer la base en el sistema operativo. SQLite no se cifra aquí.
- El servidor solo escucha en `127.0.0.1` y comprueba Host, Origin y token de petición. No lo expongas mediante proxy a una red.
- En **Operaciones**, los trabajos `chat` y `merge` exigen rutas locales y funcionan sin conexión. Necesitan sus dependencias y pesos instalados. Para usar una API, abre **Conversar**. La web no carga modelos al arrancar. `export` sigue siendo un stub. `review guide` requiere una terminal interactiva; en la web se usan la vista Revisión y los comandos explícitos de la misma cola.
- La web cataloga servicios de aplicación existentes; no valida semánticamente todas las combinaciones de sus parámetros. Los métodos internos de persistencia y el trabajo de corpus aún no integrado quedan fuera.
- La cancelación termina el proceso web, pero cualquier efecto ya confirmado por el servicio puede permanecer. Consulta el estado del dominio después de cancelar o ante un error.

## Conversaciones con Lingo

Abrir **Conversar** y elegir un directorio de Transformers bajo la raíz. Para probar la interfaz sin pesos, elegir **Simulación sin modelo**. El modo de simulación devuelve un acuse de recibo por turno. Dejar vacíos proyecto y actor permite una sesión general. Para usar reglas, indicar en Inicio una base existente, proyecto y actor con rol. Hace falta una versión ratificada activa con reglas aplicables.

El servidor verifica el contexto en cada turno y compila la versión completa. Usa el perfil único del ámbito si existe o el perfil del proyecto si pertenece al ámbito. La vista muestra versión, huella corta, perfil, reglas, relaciones y motivos de omisión. La previsualización constitucional no constituye un ensayo de evaluación. El motor local comprueba la longitud tokenizada antes de generar cuando el modelo declara su ventana.

El historial vive en un proceso por sesión. Se permiten dos sesiones simultáneas y un turno por sesión. La sesión caduca a los 15 minutos desde el inicio del último turno. Reiniciar, detener o cambiar contexto descarta la conversación. Un fallo cierra la sesión y devuelve el último texto al editor. Las conversaciones no se guardan en SQLite ni se añaden al entrenamiento. Los componentes de mensajes y el compositor se adaptaron de Lingo Playground, con atribución MIT en `chat.js`.

### Perfiles de API

La opción predeterminada es Transformers local. El servidor de Mason lee `MASON_CHAT_PROFILES` del entorno. Cada perfil identifica un modelo y una URL base compatible con Chat Completions de OpenAI. Se requiere streaming con `stream_options.include_usage` y `max_tokens`. La API puede omitir las cifras de uso. Un proveedor que solo ofrezca otro protocolo necesita su propio adaptador.

Ejemplo para un servidor de modelos que ya está escuchando en el equipo y un segundo proveedor HTTPS. Sustituye las URL y los identificadores de modelo por los de tu instalación.

```bash
# Configurar los destinos del chat sin incluir credenciales
export MASON_CHAT_PROFILES='{
  "lab": {"base_url":"http://127.0.0.1:8000/v1","model":"modelo-local"},
  "externo": {"base_url":"https://proveedor.example/v1","model":"modelo-remoto","allowed_releases":[]}
}'
mason web --root /ruta/al/espacio
```

Configura la credencial del perfil `externo` en la variable de entorno `MASON_CHAT_EXTERNO_API_KEY` mediante tu gestor de secretos antes de iniciar Mason. La variable se deriva del alias en mayúsculas. Usa alias de hasta 40 caracteres con letras minúsculas ASCII, números y guion bajo, empezando por una letra. Solo `127.0.0.1` y `[::1]` admiten HTTP o ausencia de clave. En ese caso, si falta la clave, Lingo usa un valor de relleno para el encabezado de autorización. Evita credenciales en la URL, el nombre del modelo, el JSON y la línea de comandos. Reinicia el servidor para cambiar la configuración.

- En **Conversar**, elige el perfil, comprueba el destino y el modelo y confirma el envío. Cada turno transmite el historial de la sesión, el mensaje nuevo y las instrucciones del sistema. Estas pueden incluir reglas, identificadores de revisiones y relaciones. El navegador solo habla con Mason. No se adjuntan documentos ni la base SQLite. Revisa también la información que pegues en tus mensajes. El proveedor puede cobrar por uso o retener datos. Detener o reiniciar solo elimina la copia local de la sesión.
- Para una conversación general deja vacíos el proyecto y el actor. Para una conversación constitucional se exige también que `allowed_releases` contenga la huella SHA-256 completa de la versión ratificada. Puedes consultarla en **Reglas y relaciones** tras un turno de simulación. Revisa la versión antes de autorizarla. Cada fuente vinculada debe permitir procesamiento remoto para la finalidad constitucional tanto en su revisión original como en la última registrada. Estos controles se aplican a todos los perfiles de API, incluso en el equipo local.
- En una terminal con el mismo entorno, `mason chat api:lab "Hola" --allow-api` envía un único turno. `--system` permite indicar instrucciones literales. La CLI de chat no carga una constitución automáticamente. Para usar pesos locales, ejecuta `mason chat /ruta/al/modelo "Hola"`. Si el comando no está instalado, usa `python -m mason.cli` en lugar de `mason` desde el repositorio.

No hay cambio automático de proveedor ante un error. Las llamadas no siguen redirecciones ni usan proxies del entorno. La configuración de chat no habilita proveedores remotos para extracción, generación de datos, jueces ni evaluaciones CAI-19 y CAI-24.

## Operaciones de evaluación

En el editor avanzado, `{"$inference_config": ...}` recibe el objeto de `InferenceConfig.to_dict()`. Para ensayos con `$fake_target` usar `{"$token_counter":"fixture"}` en `token_counter`. Para CAI-24 usar también ese valor en `judge_token_counter` con `$fake_provider`. El servidor deriva la identidad del doble correspondiente. Para test, congelar la misma identidad que usa `synthetic_counter`. Los contadores heurísticos son solo para previsualizar. Las evaluaciones de modelos reales se ejecutan por la API Python.
