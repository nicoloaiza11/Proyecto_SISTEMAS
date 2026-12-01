"""
Pruebas de inicializar_soltat (admin, configurar, verificar). Corren SOLO sobre la
base temporal de test. Los CUIT y nombres de usuario de estas pruebas son ficticios.
"""
import copy
import json
import os
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from accounts.models import Administrador, EmpresaAcopio, OperadorAcopio, Productor, Recorredor, Usuario
from turnos import inicializacion
from turnos.models import MarcaBase, Rampa

CLAVE = 'Garita-Perico-2026-xq'

CONFIG = {
    'empresas': [
        {'usuario': 'emp_prueba_a', 'cuit': '30100000001', 'nombre': 'Empresa de prueba A', 'email': '',
         'telefono': '', 'capacidad_diaria_kg': 250_000, 'velocidad_descarga_kg_hora': 20_000,
         'horario_preferente': 'TARDE', 'rampas': [1, 2, 3, 4, 5]},
        {'usuario': 'emp_prueba_b', 'cuit': '30100000002', 'nombre': 'Empresa de prueba B', 'email': 'b@prueba.test',
         'telefono': '+54 0 0000 00-0000', 'capacidad_diaria_kg': 220_000, 'velocidad_descarga_kg_hora': 17_500,
         'horario_preferente': 'MANANA', 'rampas': [3, 4, 5]},
    ],
}

PRODUCCION = dict(
    SOLTAT_ENTORNO='produccion', DEBUG=False, SECRET_KEY='k' * 30 + 'Xy7#pQ2!mN9$vB4&zL6@wR8^tY3*uI5',
    ALLOWED_HOSTS=['soltat.prueba.test'], CSRF_TRUSTED_ORIGINS=['https://soltat.prueba.test'],
)


def archivo_config_temporal():
    """Archivo de configuración único en la carpeta temporal del sistema (no en el proyecto)."""
    descriptor, nombre = tempfile.mkstemp(prefix='soltat_config_', suffix='.json')
    with os.fdopen(descriptor, 'w', encoding='utf-8') as archivo:
        json.dump(CONFIG, archivo)
    return Path(nombre)


def marcar_produccion():
    return MarcaBase.objects.create(tipo=MarcaBase.PRODUCCION, origen=MarcaBase.ORIGEN_INICIALIZACION)


def comando(*args):
    salida = StringIO()
    call_command('inicializar_soltat', *args, stdout=salida)
    return salida.getvalue()


def admin(**extra):
    datos = dict(usuario='jefe.sistemas', cuit='20123456789', email='jefe@prueba.test', clave=CLAVE)
    datos.update(extra)
    return inicializacion.crear_administrador(datos.pop('usuario'), datos.pop('cuit'), datos.pop('email'),
                                              datos.pop('clave'), **datos)


@override_settings(SOLTAT_ENTORNO='pruebas')
class AdminTests(TestCase):

    def test_exige_base_de_produccion(self):
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'marcar-produccion'):
            admin()
        self.assertFalse(Usuario.objects.exists())

    def test_crea_el_administrador_con_su_perfil(self):
        marcar_produccion()
        self.assertEqual(admin(nombre='Ana', apellido='Gómez'), 'creado')
        usuario = Usuario.objects.get()
        self.assertEqual(usuario.tipo, 'administrador')
        perfil = Administrador.objects.get(pk=usuario.pk)
        self.assertTrue(perfil.is_superuser and perfil.is_staff and perfil.is_active)
        self.assertTrue(perfil.check_password(CLAVE))
        self.assertEqual((perfil.cuit_dni, perfil.email, perfil.first_name), ('20123456789', 'jefe@prueba.test', 'Ana'))

    def test_repetir_no_duplica_ni_cambia_la_clave(self):
        marcar_produccion()
        admin()
        self.assertEqual(admin(clave='Otra-Clave-Distinta-2026'), 'sin cambios')
        self.assertEqual(Usuario.objects.count(), 1)
        self.assertTrue(Administrador.objects.get().check_password(CLAVE))
        self.assertEqual(admin(clave='Otra-Clave-Distinta-2026', cambiar_clave=True), 'clave actualizada')
        self.assertTrue(Administrador.objects.get().check_password('Otra-Clave-Distinta-2026'))

    def test_contrasenas_debiles_se_rechazan(self):
        marcar_produccion()
        for clave in ('corta1!', '1234567890123', 'password123', 'jefe.sistemas2026'):
            with self.subTest(clave=clave), self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'Contraseña rechazada'):
                admin(clave=clave)
        self.assertFalse(Usuario.objects.exists())

    def test_datos_invalidos_o_de_demo_se_rechazan(self):
        marcar_produccion()
        for datos in ({'usuario': 'admin'}, {'cuit': '20000000001'}, {'cuit': '20-12345678-9'},
                      {'email': 'sin-arroba'}, {'usuario': 'PENDIENTE'}, {'usuario': 'con espacio'}):
            with self.subTest(datos=datos), self.assertRaises(inicializacion.ErrorInicializacion):
                admin(**datos)
        self.assertFalse(Usuario.objects.exists())

    def test_no_convierte_usuarios_existentes(self):
        marcar_produccion()
        Productor.objects.create_user(username='prod.real', password=CLAVE, cuit_dni='20123456789')
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'no se convierte'):
            admin()
        # Usuario sin perfil (como el que crea createsuperuser)
        Usuario.objects.create_user(username='jefe2', password=CLAVE, cuit_dni='20111222333')
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'no se convierte'):
            admin(usuario='jefe2', cuit='20111222333')
        # Usuario y CUIT de dos personas distintas
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'dos personas distintas'):
            admin(usuario='jefe2', cuit='20123456789')
        self.assertFalse(Administrador.objects.exists())

    def test_comando_con_clave_desde_el_entorno(self):
        marcar_produccion()
        with mock.patch.dict(os.environ, {'SOLTAT_ADMIN_PASSWORD': CLAVE}):
            salida = comando('admin', '--usuario', 'jefe.sistemas', '--cuit', '20123456789',
                             '--email', 'jefe@prueba.test', '--clave-desde-entorno')
        self.assertIn('creado con su perfil', salida)
        self.assertTrue(Administrador.objects.get().check_password(CLAVE))

    def test_comando_con_claves_distintas_no_crea_nada(self):
        marcar_produccion()
        with mock.patch('getpass.getpass', side_effect=[CLAVE, CLAVE + 'x']):
            with self.assertRaisesMessage(CommandError, 'no coinciden'):
                comando('admin', '--usuario', 'jefe.sistemas', '--cuit', '20123456789', '--email', 'jefe@prueba.test')
        self.assertFalse(Usuario.objects.exists())


@override_settings(SOLTAT_ENTORNO='pruebas')
class ConfigurarTests(TestCase):

    def setUp(self):
        marcar_produccion()

    def assertNadaCreado(self):
        self.assertFalse(EmpresaAcopio.objects.exists())
        self.assertEqual(sorted(Rampa.objects.values_list('numero', flat=True)), [1, 2, 3, 4, 5])
        self.assertFalse(Rampa.empresas.through.objects.exists())

    def test_la_plantilla_con_pendientes_no_crea_nada(self):
        plantilla = json.loads((Path(settings.BASE_DIR) / 'config_inicial.ejemplo.json').read_text(encoding='utf-8'))
        with self.assertRaises(inicializacion.ErrorInicializacion) as ctx:
            inicializacion.configurar(plantilla)
        texto = '\n'.join(ctx.exception.motivos)
        self.assertEqual(texto.count('PENDIENTE en'), 3)
        self.assertNotIn('cantidad_rampas', texto)
        self.assertNadaCreado()

    def test_exige_base_de_produccion(self):
        MarcaBase.objects.all().delete()
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'marcar-produccion'):
            inicializacion.configurar(CONFIG)
        self.assertNadaCreado()

    def test_aplica_empresas_y_reparto_sin_claves(self):
        resumen = inicializacion.configurar(CONFIG)
        self.assertTrue(resumen['acciones'])
        a = EmpresaAcopio.objects.get(cuit_dni='30100000001')
        b = EmpresaAcopio.objects.get(cuit_dni='30100000002')
        self.assertEqual((a.capacidad_diaria_kg, a.velocidad_descarga_kg_hora, a.horario_preferente), (250_000, 20_000, 'TARDE'))
        self.assertFalse(a.has_usable_password() or b.has_usable_password(), 'Las claves se definen en /admin')
        self.assertEqual(sorted(a.rampas.values_list('numero', flat=True)), [1, 2, 3, 4, 5])
        self.assertEqual(sorted(b.rampas.values_list('numero', flat=True)), [3, 4, 5])
        self.assertEqual(Usuario.objects.get(pk=a.pk).tipo, 'empresaacopio')

    def test_repetir_es_idempotente_y_las_diferencias_exigen_actualizar(self):
        inicializacion.configurar(CONFIG)
        self.assertEqual(inicializacion.configurar(CONFIG)['acciones'], [])
        cambiada = copy.deepcopy(CONFIG)
        cambiada['empresas'][1]['capacidad_diaria_kg'] = 210_000
        cambiada['empresas'][1]['rampas'] = [4, 5]
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, '--actualizar'):
            inicializacion.configurar(cambiada)
        b = EmpresaAcopio.objects.get(cuit_dni='30100000002')
        self.assertEqual((b.capacidad_diaria_kg, sorted(b.rampas.values_list('numero', flat=True))), (220_000, [3, 4, 5]))
        inicializacion.configurar(cambiada, actualizar=True)
        b.refresh_from_db()
        self.assertEqual((b.capacidad_diaria_kg, sorted(b.rampas.values_list('numero', flat=True))), (210_000, [4, 5]))
        self.assertEqual(EmpresaAcopio.objects.count(), 2)

    def test_el_acopio_tiene_cinco_rampas(self):
        inicializacion.configurar(CONFIG)
        self.assertEqual(sorted(Rampa.objects.values_list('numero', flat=True)), [1, 2, 3, 4, 5])
        # Una rampa fuera de 1..5 en el archivo se rechaza sin cambiar nada.
        otra = copy.deepcopy(CONFIG)
        otra['empresas'][0]['rampas'] = [1, 2, 3, 4, 5, 6]
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'fuera de 1..5'):
            inicializacion.configurar(otra, actualizar=True)
        # Una cantidad distinta de 5 también se rechaza.
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'cantidad_rampas'):
            inicializacion.configurar(dict(CONFIG, cantidad_rampas=6), actualizar=True)
        self.assertEqual(Rampa.objects.count(), 5)

    def test_faltando_rampas_se_crean_solo_las_de_1_a_5(self):
        Rampa.objects.filter(numero__in=[4, 5]).delete()
        resumen = inicializacion.configurar(CONFIG)
        self.assertIn('crear rampa 4', resumen['acciones'])
        self.assertEqual(sorted(Rampa.objects.values_list('numero', flat=True)), [1, 2, 3, 4, 5])

    def test_el_modelo_no_admite_una_sexta_rampa(self):
        for numero in (0, 6):
            with self.subTest(numero=numero), self.assertRaises(ValidationError):
                Rampa(numero=numero).full_clean()
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Rampa.objects.create(numero=6)

    def test_valida_todo_y_no_crea_configuracion_parcial(self):
        mala = copy.deepcopy(CONFIG)
        mala['empresas'][1].update(capacidad_diaria_kg=500_000, velocidad_descarga_kg_hora=10,
                                   horario_preferente='NOCHE', rampas=[3, 9], cuit='30-1')
        mala['empresas'].append(dict(CONFIG['empresas'][0], usuario='cooperativa'))
        with self.assertRaises(inicializacion.ErrorInicializacion) as ctx:
            inicializacion.configurar(mala)
        texto = '\n'.join(ctx.exception.motivos)
        for parte in ('capacidad_diaria_kg', 'velocidad_descarga_kg_hora', 'horario_preferente',
                      'fuera de 1..5', 'CUIT inválido', 'de demostración', 'repetido'):
            self.assertIn(parte, texto)
        self.assertNadaCreado()

    def test_una_empresa_pendiente_impide_crear_las_demas(self):
        mezcla = copy.deepcopy(CONFIG)
        mezcla['empresas'][1]['velocidad_descarga_kg_hora'] = 'PENDIENTE'
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'PENDIENTE en velocidad_descarga_kg_hora'):
            inicializacion.configurar(mezcla)
        self.assertNadaCreado()

    def test_cuit_de_otro_tipo_de_usuario_es_conflicto(self):
        Productor.objects.create_user(username='prod.real', password=CLAVE, cuit_dni='30100000001')
        with self.assertRaisesMessage(inicializacion.ErrorInicializacion, 'Conflictos'):
            inicializacion.configurar(CONFIG)
        self.assertFalse(EmpresaAcopio.objects.exists())

    def test_comando_desde_archivo(self):
        ruta = archivo_config_temporal()
        try:
            self.assertIn('Configuración aplicada', comando('configurar', '--archivo', str(ruta)))
            self.assertIn('Sin cambios', comando('configurar', '--archivo', str(ruta)))
        finally:
            ruta.unlink()


@override_settings(SOLTAT_ENTORNO='pruebas')
class VerificarTests(TestCase):

    def test_base_sin_inicializar_no_esta_lista(self):
        errores, _, _ = inicializacion.verificar_instalacion()
        texto = '\n'.join(errores)
        for parte in ('marcada como producción', 'SOLTAT_ENTORNO', 'Administrador', 'empresas activas', 'operador'):
            self.assertIn(parte, texto)
        with self.assertRaisesMessage(CommandError, 'NO está lista'):
            comando('verificar')

    def preparar_instalacion_completa(self):
        marcar_produccion()
        admin()
        inicializacion.configurar(CONFIG)
        for empresa in EmpresaAcopio.objects.all():
            empresa.set_password(CLAVE)
            empresa.save()
            Recorredor.objects.create_user(username=f'rec_{empresa.username}', password=CLAVE,
                                           cuit_dni=f'2{empresa.cuit_dni[1:]}', empresa_asignada=empresa)
        OperadorAcopio.objects.create_user(username='operador.garita', password=CLAVE, cuit_dni='20999888777')

    @override_settings(**PRODUCCION)
    def test_instalacion_completa_esta_lista(self):
        self.preparar_instalacion_completa()
        errores, avisos, datos = inicializacion.verificar_instalacion()
        self.assertEqual(errores, [])
        self.assertEqual(datos['rampas'], [1, 2, 3, 4, 5])
        self.assertIn('lista para operar', comando('verificar'))

    @override_settings(**PRODUCCION)
    def test_detecta_lo_que_falta(self):
        self.preparar_instalacion_completa()
        Recorredor.objects.filter(empresa_asignada__cuit_dni='30100000002').update(is_active=False)
        EmpresaAcopio.objects.filter(cuit_dni='30100000001').update(password='!sin-clave')
        Productor.objects.create_user(username='productor', password=CLAVE, cuit_dni='20345678901')  # de demo
        texto = '\n'.join(inicializacion.verificar_instalacion()[0])
        self.assertIn('Empresa de prueba B: no tiene recorredor activo', texto)
        Rampa.objects.filter(numero=5).delete()
        self.assertIn('Las rampas deben ser exactamente 1 a 5', '\n'.join(inicializacion.verificar_instalacion()[0]))
        self.assertIn('Empresa de prueba A: no tiene contraseña', texto)
        self.assertIn('usuarios de demostración', texto)

    @override_settings(SOLTAT_ENTORNO='produccion', DEBUG=True, ALLOWED_HOSTS=['*'], CSRF_TRUSTED_ORIGINS=[])
    def test_detecta_configuracion_insegura(self):
        texto = '\n'.join(inicializacion.verificar_instalacion()[0])
        for parte in ('DEBUG', 'SECRET_KEY', 'ALLOWED_HOSTS', 'CSRF_TRUSTED_ORIGINS'):
            self.assertIn(parte, texto)

    def test_verificar_no_escribe(self):
        antes = (Usuario.objects.count(), MarcaBase.objects.count(), Rampa.objects.count())
        inicializacion.verificar_instalacion()
        self.assertEqual((Usuario.objects.count(), MarcaBase.objects.count(), Rampa.objects.count()), antes)


@override_settings(**dict(PRODUCCION, ALLOWED_HOSTS=['soltat.prueba.test', 'testserver']))
class CircuitoProduccionTests(TestCase):
    """
    Inicialización completa por comandos, en el orden documentado, y después el
    circuito operativo: solicitud, cupo, confirmación con rampa, QR e ingreso,
    pesaje, comprobante y reportes. Solo en la base temporal de test.
    """

    def inicializar_por_comandos(self, ruta_config):
        from turnos import proteccion_datos as proteccion
        # El orden importa: admin y configurar se niegan antes de marcar producción.
        with self.assertRaises(CommandError):
            comando('configurar', '--archivo', str(ruta_config))
        comando('marcar-produccion', '--base', proteccion.identificador_para_confirmar())
        with mock.patch.dict(os.environ, {'SOLTAT_ADMIN_PASSWORD': CLAVE}):
            comando('admin', '--usuario', 'jefe.sistemas', '--cuit', '20123456789',
                    '--email', 'jefe@prueba.test', '--clave-desde-entorno')
        comando('configurar', '--archivo', str(ruta_config))
        with self.assertRaisesMessage(CommandError, 'NO está lista'):
            comando('verificar')   # faltan claves de empresas, recorredores y operador
        # Lo que el administrador carga en /admin:
        for empresa in EmpresaAcopio.objects.all():
            empresa.set_password(CLAVE)
            empresa.save()
            Recorredor.objects.create_user(username=f'rec_{empresa.username}', password=CLAVE,
                                           cuit_dni=f'2{empresa.cuit_dni[1:]}', empresa_asignada=empresa)
        OperadorAcopio.objects.create_user(username='operador.garita', password=CLAVE, cuit_dni='20999888777')
        productor = Productor.objects.create_user(username='productor.prueba', password=CLAVE, cuit_dni='20555444333',
                                                  first_name='Productor', last_name='de prueba')
        from turnos.models import CupoProductor
        CupoProductor.objects.create(productor=productor, recorredor=Recorredor.objects.get(username='rec_emp_prueba_a'),
                                     cupo_maximo=100_000)
        self.assertIn('lista para operar', comando('verificar'))
        return productor

    def test_inicializacion_y_circuito_operativo_completo(self):
        from datetime import datetime
        from django.utils import timezone
        from turnos import services
        from turnos.choices import EstadoTurno
        from turnos.models import Comprobante, OcupacionRampa, RegistroOperador, Turno

        ruta = archivo_config_temporal()
        try:
            productor = self.inicializar_por_comandos(ruta)
        finally:
            ruta.unlink()
        empresa = EmpresaAcopio.objects.get(cuit_dni='30100000001')
        recorredor = Recorredor.objects.get(empresa_asignada=empresa)
        operador = OperadorAcopio.objects.get()

        # 1) Solicitud del productor (respeta su cupo) -> pendiente
        turno = services.solicitar_turno(productor, empresa, 12_000, 'MEDIANA', 'AB123CD')
        self.assertEqual(turno.estado, EstadoTurno.PENDIENTE)
        with self.assertRaises(services.TurnoError):
            services.solicitar_turno(productor, EmpresaAcopio.objects.get(cuit_dni='30100000002'), 12_000, 'MEDIANA')

        # 2) Confirmación del recorredor -> fecha, horario y una rampa 1..5 de su empresa
        services.confirmar_turno(recorredor, turno)
        turno.refresh_from_db()
        self.assertEqual(turno.estado, EstadoTurno.CONFIRMADO)
        self.assertIn(turno.rampa.numero, [1, 2, 3, 4, 5])
        self.assertTrue(empresa.rampas.filter(pk=turno.rampa_id).exists())
        self.assertTrue(OcupacionRampa.objects.filter(turno=turno).exists())

        # 3) QR del comprobante: la pantalla de verificación identifica el turno
        self.client.force_login(operador)
        pagina = self.client.get(f'/operador/ingreso/{turno.token_qr}/')
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, turno.codigo)

        # 4) Ingreso a playa (a la hora del turno) y 5) pesaje con precio -> comprobante
        momento = timezone.make_aware(datetime.combine(turno.fecha_entrega, turno.hora_inicio))
        services.registrar_ingreso_garita(operador, turno, momento=momento)
        services.registrar_pesaje_y_descarga(operador, turno, 12_150, 'MEDIANA', '3.50')
        turno.refresh_from_db()
        self.assertEqual(turno.estado, EstadoTurno.DESCARGADO)
        self.assertEqual(turno.ingreso_registrado_por_id, operador.pk)
        self.assertEqual(RegistroOperador.objects.get(turno=turno).peso_real, 12_150)
        comprobante = Comprobante.objects.get(turno=turno)
        self.assertEqual(str(comprobante.importe), '42525.00')

        # 6) Comprobante y reportes de cada perfil
        for usuario, urls in (
            (productor, ['/turnos/mis-turnos/', '/turnos/registros-historicos/', '/turnos/rendimiento/',
                         f'/turnos/comprobante/{turno.codigo}/']),
            (empresa, ['/acopio/panel/', '/acopio/historial/']),
            (recorredor, ['/recorredor/']),
            (operador, ['/operador/']),
        ):
            self.client.force_login(usuario)
            for url in urls:
                with self.subTest(usuario=usuario.username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(empresa)
        self.assertContains(self.client.get('/acopio/historial/'), turno.codigo)
        self.assertEqual(Turno.objects.count(), 1)
