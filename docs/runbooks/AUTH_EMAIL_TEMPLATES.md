# Plantillas de email de Supabase (confirmación y recuperación)

Los enlaces de los emails abren `/auth/confirm`, que verifica `token_hash` con `verifyOtp`. No dependen de nada guardado en el navegador donde empezó el registro: funcionan en otro navegador o dispositivo. El Studio manda como `redirectTo` la URL `<origen actual>/auth/confirm?next=<ruta>`, y la plantilla le añade `&token_hash=...&type=...`.

Dónde se pegan: Supabase → Authentication → Emails → Templates. Primero en **develop** (`hwcnxccqvwkcmrrgbbrr`) y, al lanzar, en **producción**.

## Requisito: Redirect URLs

Si el origen no está en Authentication → URL Configuration → Redirect URLs, Supabase cambia `{{ .RedirectTo }}` por la Site URL (sin `?`) y el enlace queda roto.

- Develop: `http://localhost:3000/**` y `https://*-waveiamusic-3974.vercel.app/**`. Verificado el 2026-12-06: el alias del preview se acepta y un origen ajeno cae a la Site URL.
- Producción: `https://www.brikmusic.online/**`, `https://brikmusic.online/**`, `https://wave-ia-studio.vercel.app/**` (ver `B4_PRODUCTION_LAUNCH_CHECKLIST.md`).

## Confirm signup

Asunto:

```
Confirma tu cuenta de BrikMaster
```

Cuerpo:

```html
<h2>Confirma tu cuenta de BrikMaster</h2>
<p>Gracias por registrarte. Toca el botón para confirmar tu correo. Puedes abrir este enlace en cualquier navegador o dispositivo.</p>
<p><a href="{{ .RedirectTo }}&token_hash={{ .TokenHash }}&type=email">Confirmar mi correo</a></p>
<p>Si no creaste una cuenta en BrikMaster, ignora este mensaje.</p>
```

## Reset Password

Asunto:

```
Crea una nueva contraseña de BrikMaster
```

Cuerpo:

```html
<h2>Crea una nueva contraseña</h2>
<p>Recibimos una solicitud para cambiar la contraseña de tu cuenta de BrikMaster. Toca el botón para elegir una nueva. Puedes abrir este enlace en cualquier navegador o dispositivo.</p>
<p><a href="{{ .RedirectTo }}&token_hash={{ .TokenHash }}&type=recovery">Crear una nueva contraseña</a></p>
<p>Si no pediste este cambio, ignora este mensaje: tu contraseña sigue igual.</p>
```

## Prueba rápida

1. Regístrate con un correo nuevo desde el preview, abre el email en **otro** navegador y toca "Confirmar mi correo": debes entrar al Studio con sesión iniciada.
2. En `/login` → "¿Olvidaste tu contraseña?", pide el enlace, ábrelo en otro navegador: debe abrir `/reset-password`; guarda una contraseña nueva e inicia sesión con ella.
3. Abre otra vez un enlace ya usado: debe llevar a `/login` con "El enlace expiró o se abrió en otro navegador. Inicia sesión con tu correo y contraseña".
