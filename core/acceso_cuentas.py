from datetime import timedelta

from django.contrib import messages
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.models import User
from django.contrib.auth.views import INTERNAL_RESET_SESSION_TOKEN, PasswordResetConfirmView
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.debug import sensitive_post_parameters
from django.utils.decorators import method_decorator

from .models import LimiteAcceso


VENTANA = timedelta(minutes=15)
MENSAJE_LIMITE = 'Demasiados intentos de inicio de sesión. Espera unos minutos e inténtalo de nuevo.'


def _clave(tipo, valor):
    return salted_hmac('hope.limite-acceso', f'{tipo}:{valor}', algorithm='sha256').hexdigest()


def _registrar(clave, limite, ahora):
    with transaction.atomic():
        contador, _ = LimiteAcceso.objects.select_for_update().get_or_create(
            clave=clave, defaults={'vence': ahora + VENTANA},
        )
        if ahora >= contador.vence:
            contador.intentos = 0
            contador.vence = ahora + VENTANA
        if contador.intentos >= limite:
            return False
        contador.intentos += 1
        contador.save(update_fields=['intentos', 'vence'])
        return True


def _identidad(identificador, usuario):
    return f'usuario:{usuario.pk}' if usuario else f'identificador:{identificador.strip().casefold()}'


def admitir_intento(request, identificador, usuario=None, *, operacion='login'):
    ahora = timezone.now()
    if cache.add('limpiar-contadores-acceso', True, 3600):
        LimiteAcceso.objects.filter(vence__lte=ahora).delete()
    limite_ip, limite_cuenta = (300, 15) if operacion == 'login' else (60, 3)
    ip = request.META.get('REMOTE_ADDR', '')
    if ip and not _registrar(_clave(f'{operacion}:ip', ip), limite_ip, ahora):
        return False
    return _registrar(_clave(operacion, _identidad(identificador, usuario)), limite_cuenta, ahora)


def limpiar_intentos_login(identificador, usuario):
    LimiteAcceso.objects.filter(clave=_clave('login', _identidad(identificador, usuario))).delete()


class FormularioAdminProtegido(AdminAuthenticationForm):
    def clean(self):
        nombre = self.cleaned_data.get('username')
        if nombre and self.cleaned_data.get('password'):
            usuario = User.objects.filter(username=nombre).first()
            if not admitir_intento(self.request, nombre, usuario):
                raise ValidationError(MENSAJE_LIMITE)
        datos = super().clean()
        if self.get_user() is not None:
            limpiar_intentos_login(nombre, self.get_user())
        return datos


class ConfirmarRecuperacion(PasswordResetConfirmView):
    template_name = 'reset_form.html'
    success_url = reverse_lazy('inicio')

    @method_decorator(sensitive_post_parameters())
    def dispatch(self, *args, **kwargs):
        respuesta = super().dispatch(*args, **kwargs)
        respuesta['Referrer-Policy'] = 'no-referrer'
        return respuesta

    def get_user(self, uidb64):
        usuario = super().get_user(uidb64)
        return usuario if usuario and usuario.is_active else None

    @transaction.atomic
    def form_valid(self, form):
        usuario = User.objects.select_for_update().filter(pk=self.user.pk, is_active=True).first()
        token = self.request.session.get(INTERNAL_RESET_SESSION_TOKEN)
        if usuario is None or token is None or not self.token_generator.check_token(usuario, token):
            self.request.session.pop(INTERNAL_RESET_SESSION_TOKEN, None)
            self.validlink = False
            return self.render_to_response(self.get_context_data(), status=400)
        form.user = usuario
        respuesta = super().form_valid(form)
        limpiar_intentos_login(usuario.username, usuario)
        messages.success(self.request, 'Tu contraseña se actualizó. Ya puedes iniciar sesión.')
        return respuesta
