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
- `chat` y `merge` exigen rutas de modelo locales y ejecutan en modo offline; necesitan sus dependencias y pesos instalados. La web no carga modelos al arrancar. `export` sigue siendo un stub. `review guide` requiere una terminal interactiva; en la web se usan la vista Revisión y los comandos explícitos de la misma cola.
- La web cataloga servicios de aplicación existentes; no valida semánticamente todas las combinaciones de sus parámetros. Los métodos internos de persistencia y el trabajo de corpus aún no integrado quedan fuera.
- La cancelación termina el proceso web, pero cualquier efecto ya confirmado por el servicio puede permanecer. Consulta el estado del dominio después de cancelar o ante un error.
