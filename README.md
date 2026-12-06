# IPTVLineShare (Enigma2 / OpenViX)

Plugin para receptores **Enigma2 / OpenViX** (probado en **Vu+ Solo 4K** con Python 3.14) que permite **compartir una Ãºnica lÃ­nea IPTV** entre el receptor principal (**Master**) y hasta **3 dispositivos esclavos** en red local (otros decos Enigma2 como Vu+ Duo o reproductores VLC/Smart TV), con soporte de **Espejo (Mirror)** y **Zapping sincronizado**.

## CaracterÃ­sticas principales
- **InstalaciÃ³n solo en el receptor Master:** los decos esclavos Enigma2 se controlan por OpenWebif sin instalar nada en ellos.
- **Hasta 3 esclavos configurables** (IP, nombre, tipo Enigma2 o Pasivo, permiso para cambiar el canal al Master).
- **Motor FFmpeg con Watchdog y `killpg`:** evita procesos zombis que bloqueen tu Ãºnica conexiÃ³n IPTV durante la noche.
- **PolÃ­ticas de sincronizaciÃ³n:**
  - `bidirectional`: cualquier dispositivo autorizado cambia el canal de todos.
  - `slave_when_standby`: los esclavos cambian libremente si el Master estÃ¡ en Standby.
  - `master_only`: solo el Master decide el canal.
- **Gestor seguro de Bouquets:** activa/desactiva el modo Relay convirtiendo los bouquets entre URL directa y `127.0.0.1:8888` con copia de seguridad automÃ¡tica.
- **ExportaciÃ³n automÃ¡tica para Esclavos:** sirve `http://<MASTER_IP>:8888/slave/bouquet.tv` y `http://<MASTER_IP>:8888/slave.m3u`.

## Desarrollo en Visual Studio 2026
1. Abre la carpeta `C:\dev\IPTVLineShare` en **Visual Studio 2026** (carga de trabajo *Desarrollo de Python*).
2. Ejecuta los tests unitarios en Windows: `python -m unittest discover -s tests`
3. Edita la IP de tu receptor en `scripts\deploy.ps1` y ejecÃºtalo para desplegar por SSH/SCP al Vu+ Solo 4K.