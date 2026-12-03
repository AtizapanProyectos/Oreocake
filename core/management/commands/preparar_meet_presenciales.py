from datetime import date
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from core.meet_sesiones import asegurar_meet
from core.models import Cita


class Command(BaseCommand):
    help = 'Vista previa de presenciales próximas sin Meet. --ejecutar crea eventos sin reenviar correos.'

    def add_arguments(self, parser):
        parser.add_argument('--ejecutar', action='store_true')
        parser.add_argument('--desde', type=date.fromisoformat, help='Fecha inicial inclusiva YYYY-MM-DD; nunca incluye sesiones pasadas.')
        parser.add_argument('--limite', type=int, default=100)

    def handle(self, *args, **options):
        if not 1 <= options['limite'] <= 1000:
            raise CommandError('El límite debe estar entre 1 y 1000.')
        ahora = timezone.localtime()
        citas = Cita.objects.filter(
            modalidad='Presencial', estado='Confirmada', psicologo__isnull=False,
        ).filter(Q(fecha__gt=ahora.date()) | Q(fecha=ahora.date(), hora__gte=ahora.time().replace(tzinfo=None)))
        if options.get('desde'):
            citas = citas.filter(fecha__gte=options['desde'])
        citas = citas.exclude(registro_llegada='No Vino')
        citas = citas.filter(Q(enlace_meet__isnull=True) | Q(enlace_meet='') |
                             Q(id_evento_google__isnull=True) | Q(id_evento_google='')).order_by('fecha', 'hora', 'pk')
        self.stdout.write(f'Citas pendientes: {citas.count()}')
        self.stdout.write('EJECUCIÓN' if options['ejecutar'] else 'VISTA PREVIA: no se crearán eventos ni se enviarán correos.')
        for cita in citas[:options['limite']]:
            resultado = ('Meet disponible' if asegurar_meet(cita.pk) else 'Pendiente; puede reintentar') if options['ejecutar'] else 'Sin cambios'
            self.stdout.write(f'Cita {cita.pk}: {cita.fecha} {cita.hora} — {resultado}')
