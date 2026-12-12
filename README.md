# Lee y edita el código de tu servidor desde ChatGPT web

ImpulsaAI Repo Bridge conecta **ChatGPT web con un repositorio Git que ya existe en tu servidor Linux**. Puedes consultar la revisión actual, localizar archivos y leer código. Si decides habilitar escritura, puedes reemplazar un fragmento único de un archivo versionado.

El conector trabaja sobre el directorio que elijas. No clona el proyecto, no ofrece una terminal remota y no ejecuta el código editado. Tampoco hace commits, despliegues ni llamadas a modelos de generación. Si otro sistema despliega al guardar un archivo, esa automatización sigue activa.

**Versión inicial para evaluación.** Empieza en modo lectura. Antes de conectarlo a producción, revisa las rutas, los permisos y el contenido que tu instalación puede compartir con ChatGPT.

## Componentes

| Archivo | Función |
| --- | --- |
| [bridge.py](bridge.py) | Servicio en el VPS. Verifica la firma y opera sobre un directorio Git. |
| [worker.mjs](worker.mjs) | Adaptador MCP para un Site privado de ChatGPT. Firma solicitudes bajo la identidad autorizada. |
| [test_bridge.py](test_bridge.py) | Pruebas locales con un repositorio temporal y claves de prueba efímeras. |

Necesitas Python 3.11 o superior con `cryptography`, Git, OpenSSL y un dominio con HTTPS. Los ejemplos de servicio usan systemd y Nginx. Para las pruebas se necesita Node.js 22 o superior. La integración de ejemplo requiere que tu cuenta permita publicar Sites privados con herramientas MCP y configurar secretos de servidor.

## 1. Comprueba el paquete

Descarga el código del conector en un directorio distinto al proyecto que vas a consultar. En Debian o Ubuntu con los requisitos instalados puedes usar los paquetes del sistema.

```bash
git clone https://github.com/impulsaaicompany-web/impulsaai-repo-bridge.git
cd impulsaai-repo-bridge
python3 -c 'import cryptography'
node --version
python3 -B -m unittest -v test_bridge
```

Si falta el módulo de Python, instala `python3-cryptography` con el gestor de tu distribución. El test firma una petición con el adaptador JavaScript, la valida en Python y comprueba lectura, edición, conflictos y restricciones. No requiere cuentas de pago ni contacto con un servidor real.

## 2. Genera claves propias

En un equipo de administración de confianza y fuera de cualquier repositorio, genera un par P-256 nuevo para cada instalación.

```bash
umask 077
mkdir repo-bridge-signing && cd repo-bridge-signing
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out signing.pem
openssl pkey -in signing.pem -pubout -out verify.pem
openssl pkcs8 -topk8 -nocrypt -in signing.pem -outform DER | openssl base64 -A > signing.b64
```

Copia **solo** `verify.pem` al VPS. El contenido de `signing.b64` se guarda como secreto del Site desde su administrador de configuración. No lo pegues en conversaciones, código fuente, variables de cliente ni incidencias de GitHub. Protege y custodia cualquier copia privada fuera del proyecto. La clave de firma permite ejercer los permisos que concedas al servicio.

## 3. Configura el VPS

Este ejemplo usa el proyecto existente `/srv/proyecto`, que pertenece a un usuario **sin privilegios** llamado `proyecto`. Sustituye ambos valores. Escoge una cuenta sin acceso a Docker, sudo ni otras aplicaciones. El servicio rechaza el usuario root. El repositorio debe tener al menos un commit. El propietario del repositorio debe poder ejecutar `git status` en él.

En el VPS, desde el directorio del conector y con la clave pública en la ruta indicada, instala los dos archivos fuera del proyecto editable.

```bash
sudo install -d -m 0755 /opt/repo-bridge
sudo install -m 0644 bridge.py /opt/repo-bridge/bridge.py
sudo install -m 0644 /ruta/a/verify.pem /opt/repo-bridge/verify.pem
```

Crea `/etc/systemd/system/repo-bridge.service` con este contenido.

```ini
[Unit]
Description=Repo Bridge
After=network.target

[Service]
User=proyecto
Group=proyecto
Environment=BRIDGE_ROOT=/srv/proyecto
Environment=BRIDGE_PUBLIC_KEY=/opt/repo-bridge/verify.pem
Environment=BRIDGE_WRITE=no
ExecStart=/usr/bin/python3 -IB /opt/repo-bridge/bridge.py
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
MemoryMax=256M
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now repo-bridge
sudo systemctl is-active repo-bridge
```

Dentro del bloque HTTPS existente de tu dominio en Nginx, añade esta ruta. Mantén el puerto 8816 limitado a la interfaz local.

```nginx
location = /repo-bridge/v1 {
    limit_except POST { deny all; }
    client_max_body_size 120k;
    client_body_buffer_size 120k;
    proxy_read_timeout 15s;
    proxy_set_header X-Bridge-Signature $http_x_bridge_signature;
    proxy_pass http://127.0.0.1:8816;
}
```

```bash
sudo nginx -t && sudo systemctl reload nginx
curl -s -o /dev/null -w '%{http_code}\\n' -d '{}' https://tu-dominio.example/repo-bridge/v1
```

La consulta sin firma debe devolver **403**. No uses redirecciones para esta ruta. Mantén sincronizado el reloj del VPS.

## 4. Conecta ChatGPT web

El adaptador presupone que la plataforma autentica el acceso y entrega el encabezado verificado `oai-authenticated-user-id`. No publiques el adaptador en un servidor que acepte ese encabezado directamente de Internet.

1. Abre un chat de trabajo con acceso a Sites y adjunta `worker.mjs` o indica la URL de este repositorio. Usa la petición que aparece más abajo.
2. Abre el Site privado con tu propia cuenta. Inicialmente la página muestra `your_site_user_id`. Es el identificador de tu sesión en ese Site.
3. Configura los valores de la tabla en el entorno de servidor del Site. Usa un campo de secretos para la clave. Si tu cuenta carece de un mecanismo seguro para introducirla, detente antes de activar el conector.
4. Vuelve a publicar el mismo Site privado. Su página debe mostrar la revisión Git y `write: false`. Instala o conecta la aplicación creada por el Site si tu cuenta lo solicita.
5. Abre otro chat y selecciona tu aplicación. Prueba con «Consulta la revisión actual con repo_status y busca archivos que contengan README. No edites nada».

> Crea un Site privado de uso personal llamado Repo Bridge con el archivo worker.mjs como Worker ES module. Usa el servidor tal como está, publica el módulo como dist/server/index.js con la capacidad mcp en .openai/hosting.json y conserva POST /mcp. Comprueba que el Site sea exclusivo del propietario. No solicites ni imprimas claves. Indícame dónde configurar los secretos del servidor y cómo instalar la aplicación del Site.

| Nombre | Valor |
| --- | --- |
| `BRIDGE_OWNER_ID` | El identificador de tu cuenta dentro del Site. |
| `BRIDGE_URL` | La URL HTTPS completa que termina en `/repo-bridge/v1`. |
| `BRIDGE_SIGNING_KEY` | Secreto con el contenido base64 de la clave privada PKCS#8. |

## 5. Edición opcional

Para habilitarla, cambia `BRIDGE_WRITE=no` por `BRIDGE_WRITE=yes` y añade estas directivas a la sección `[Service]`. Ajusta los directorios a tu proyecto. Puedes limitar la primera ruta a una subcarpeta autorizada. El ejemplo presupone un repositorio normal con un directorio `.git`.

```ini
ReadWritePaths=/srv/proyecto
ReadOnlyPaths=/srv/proyecto/.git
```

Ejecuta `sudo systemctl daemon-reload && sudo systemctl restart repo-bridge`. Repite la consulta de estado. La escritura exige un archivo existente propiedad de la cuenta del servicio, un SHA-256 vigente y una coincidencia literal única. Si hay conflicto, vuelve a leer y revisa los cambios. No reintentes una escritura a ciegas.

| Herramienta | Parámetros |
| --- | --- |
| `repo_status` | Sin parámetros. Devuelve el commit actual y el modo de escritura. |
| `repo_files` | `contains` opcional. Hasta 100 rutas que coincidan. |
| `repo_read` | `path` y `offset` opcional en caracteres. Hasta 20 000 caracteres y el hash del archivo completo. |
| `repo_replace` | `path`, `sha256`, `before` y `after`. Sustituye una sola coincidencia. |

## Alcance y límites

- Los resultados de lectura salen del VPS hacia tu Site y ChatGPT. Selecciona un repositorio sin credenciales ni datos de clientes. Los filtros de nombres y patrones pueden omitir información sensible o descartar archivos legítimos.
- Solo se aceptan archivos de texto versionados de hasta 1 MB, con extensiones admitidas y rutas sencillas. No se crean ni eliminan archivos del proyecto mediante las herramientas. Se rechazan enlaces simbólicos, enlaces duros y rutas ocultas.
- El servicio sustituye el archivo con un temporal en la misma carpeta. Conserva permisos tradicionales y grupo. No conserva ACL especiales ni atributos extendidos. No edites archivos que dependan de ellos.
- El control de versión reduce los conflictos y no es un bloqueo distribuido. Evita escritores simultáneos. La deduplicación de firmas es local al proceso y se reinicia junto con el servicio. La ventana temporal es de 60 segundos.
- Revisa los cambios antes de ejecutar o desplegar código. Evita repositorios con despliegues automáticos al guardar. El servicio de ejemplo está pensado para un único operador de confianza.
- Para desactivar el acceso, ejecuta `sudo systemctl disable --now repo-bridge`, retira la ruta de Nginx, valida y recarga su configuración. Retira el secreto y desconecta la aplicación privada. Si una clave se expone, sustituye el par completo.

## Licencia

[MIT](LICENSE) · ImpulsaAI
