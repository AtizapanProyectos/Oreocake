"""Operaciones compartidas sobre el único modelo de bloqueos de agenda."""
from datetime import date, datetime, timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import BloqueoAgendaPsicologo, Cita


def ficha(bloque):
    return {'id': bloque.pk, 'psicologo_id': bloque.psicologo_id, 'fecha': str(bloque.fecha),
            'fecha_fin': str(bloque.fecha_fin) if bloque.fecha_fin else None,
            'dia_completo': bloque.dia_completo, 'categoria': bloque.categoria,
            'grupo': str(bloque.grupo) if bloque.grupo else None,
            'hora_inicio': bloque.hora_inicio.strftime('%H:%M') if bloque.hora_inicio else None,
            'hora_fin': bloque.hora_fin.strftime('%H:%M') if bloque.hora_fin else None,
            'motivo': bloque.motivo, 'activo': bloque.activo}


def miembros(bloque):
    if not bloque.grupo:
        return [bloque]
    return list(BloqueoAgendaPsicologo.objects.filter(grupo=bloque.grupo).order_by('pk'))


def preparar(data, doctor):
    """Acepta el contrato histórico de una fecha y el nuevo lote de tramos."""
    from .views import parsear_hora_flexible
    tramos = data.get('tramos', [data])
    if not isinstance(tramos, list) or not 1 <= len(tramos) <= 100:
        raise ValidationError('Añade entre 1 y 100 periodos o fechas.')
    categoria = data.get('categoria', 'bloqueo')
    motivo = str(data.get('motivo') or '').strip()
    if not 5 <= len(motivo) <= 150:
        raise ValidationError('El motivo del bloqueo debe tener entre 5 y 150 caracteres.')
    bloques, firmas = [], set()
    for tramo in tramos:
        if not isinstance(tramo, dict) or type(tramo.get('dia_completo', False)) is not bool:
            raise ValidationError('Revisa las fechas y la opción de día completo.')
        completo = tramo.get('dia_completo', False)
        bloque = BloqueoAgendaPsicologo(
            psicologo=doctor, categoria=categoria, motivo=motivo,
            fecha=date.fromisoformat(tramo['fecha']),
            fecha_fin=date.fromisoformat(tramo['fecha_fin']) if tramo.get('fecha_fin') else None,
            dia_completo=completo,
            hora_inicio=None if completo else parsear_hora_flexible(tramo['hora_inicio']),
            hora_fin=None if completo else parsear_hora_flexible(tramo['hora_fin']),
        )
        # La unicidad se valida al guardar, con los registros anteriores identificados.
        bloque.full_clean(validate_unique=False, validate_constraints=False)
        firma = (bloque.fecha, bloque.fecha_fin or bloque.fecha, bloque.hora_inicio, bloque.hora_fin)
        if firma in firmas:
            raise ValidationError('Hay fechas u horarios duplicados en el conjunto.')
        firmas.add(firma)
        bloques.append((tramo.get('id'), bloque))
    return bloques


def conflictos(bloques, solo_futuras=True):
    from .agenda_recepcion import vigentes
    if not bloques:
        return []
    qs = vigentes(Cita.objects.filter(
        psicologo_id__in={b.psicologo_id for b in bloques},
        fecha__range=(min(b.fecha for b in bloques)-timedelta(days=1), max(b.fecha_fin or b.fecha for b in bloques)),
    )).select_related('paciente').order_by('fecha', 'hora', 'pk')
    ahora = timezone.localtime().replace(tzinfo=None)
    return [c for c in qs if (not solo_futuras or (
        c.estado in ('Confirmada', 'Pendiente') and datetime.combine(c.fecha, c.hora) > ahora
    )) and any(b.psicologo_id == c.psicologo_id and b.solapa(c.fecha, c.hora) for b in bloques)]


def cita_ficha(cita):
    return {'id': cita.pk, 'paciente': cita.paciente.get_full_name() or cita.paciente.username,
            'fecha': str(cita.fecha), 'hora': cita.hora.strftime('%H:%M'), 'estado': cita.estado,
            'modalidad': cita.modalidad, 'servicio': cita.tipo_sesion}
