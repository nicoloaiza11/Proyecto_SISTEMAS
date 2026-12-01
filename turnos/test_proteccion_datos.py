"""
Pruebas de la protección de datos de demostración (turnos/proteccion_datos.py,
seed_data e inicializar_soltat). Corren SOLO sobre la base temporal de test.
"""
import threading
import time as reloj
from datetime import time
from io import StringIO

from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.db.models import F
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import EmpresaAcopio, Productor
from turnos import proteccion_datos as proteccion
from turnos import services
from turnos.choices import EstadoTurno
from turnos.models import (
    Comprobante, CupoProductor, MarcaBase, OcupacionRampa, Rampa, RegistroOperador, Turno,
)


def seed(**opciones):
    salida = StringIO()
    call_command('seed_data', stdout=salida, **opciones)
    return salida.getvalue()


def cargar_demo():
    return seed(nueva_base_demo=proteccion.identificador_para_confirmar())


def adoptar(**opciones):
    """Adopción indicando el nombre exacto de la base (obligatorio en PostgreSQL)."""
    return seed(adoptar_base_existente=True, base=proteccion.identificador_para_confirmar(), **opciones)


def crear_turno_manual(codigo, patente, con_fecha):
    """Como los dos turnos de prueba manual del db.sqlite3 actual (patentes tecleadas a mano)."""
    return Turno.objects.create(
        codigo=codigo, productor=Productor.objects.get(username='productor'),
        empresa=EmpresaAcopio.objects.get(username='allianceone'), kilos_estimados=5555,
        patente_vehiculo=patente, corte_tabaco='BAJERA', estado=EstadoTurno.PENDIENTE,
        fecha_entrega=timezone.localdate() if con_fecha else None,
    )


@override_settings(SOLTAT_ENTORNO='pruebas')
class BaseNuevaYProduccionTests(TestCase):

    def test_base_vacia_se_marca_como_demo_con_manifiesto_completo(self):
        cargar_demo()
        marca = MarcaBase.objects.get()
        self.assertEqual((marca.tipo, marca.origen), (MarcaBase.DEMO, MarcaBase.ORIGEN_SEED))
        registros = marca.manifiesto['registros']
        self.assertEqual(len(registros['usuarios']), 12)
        self.assertEqual(len(registros['turnos']), Turno.objects.count())
        for tabla, modelo in (('ocupaciones', OcupacionRampa), ('pesajes', RegistroOperador),
                              ('comprobantes', Comprobante), ('cupos', CupoProductor), ('rampas', Rampa)):
            with self.subTest(tabla=tabla):
                self.assertGreater(modelo.objects.count(), 0)
                self.assertEqual(len(registros[tabla]), modelo.objects.count())
        self.assertEqual(proteccion.problemas_para_reset(marca.manifiesto), [])

    def test_sin_marca_no_escribe_nada(self):
        with self.assertRaisesMessage(CommandError, '--nueva-base-demo'):
            seed()
        self.assertFalse(MarcaBase.objects.exists())
        self.assertEqual(Turno.objects.count(), 0)

    def test_nombre_de_base_incorrecto(self):
        with self.assertRaisesMessage(CommandError, 'nombre exacto de la base'):
            seed(nueva_base_demo='otra_base')
        self.assertFalse(MarcaBase.objects.exists())

    def test_entornos_no_permitidos(self):
        for entorno in ('produccion', 'indeterminado'):
            with self.subTest(entorno=entorno), override_settings(SOLTAT_ENTORNO=entorno):
                with self.assertRaisesMessage(CommandError, 'entorno'):
                    cargar_demo()
                self.assertFalse(MarcaBase.objects.exists())

    def test_base_con_datos_sin_marca_no_acepta_base_nueva(self):
        Productor.objects.create_user(username='real', password='x' * 12, cuit_dni='20999999999')
        with self.assertRaisesMessage(CommandError, 'base vacía'):
            cargar_demo()
        with self.assertRaisesMessage(CommandError, '--adoptar-base-existente'):
            seed()
        self.assertFalse(MarcaBase.objects.exists())

    def test_base_demo_con_datos_no_se_recarga_sin_reset(self):
        cargar_demo()
        antes = proteccion.leer_registros()
        self.assertIn('ya tiene datos', seed())
        self.assertEqual(proteccion.leer_registros(), antes)

    @override_settings(SOLTAT_ENTORNO='demo', DEBUG=True)
    def test_produccion_nunca_ejecuta_seed_aunque_el_entorno_diga_demo(self):
        MarcaBase.objects.create(tipo=MarcaBase.PRODUCCION, origen=MarcaBase.ORIGEN_INICIALIZACION)
        nombre = proteccion.identificador_para_confirmar()
        for opciones in ({}, {'nueva_base_demo': nombre}, {'reset': True, 'confirmar': True},
                         {'adoptar_base_existente': True}):
            with self.subTest(opciones=opciones), self.assertRaises(CommandError):
                seed(**opciones)
        self.assertFalse(Productor.objects.exists())

    def test_el_tipo_de_marca_no_cambia(self):
        marca = MarcaBase.objects.create(tipo=MarcaBase.DEMO, origen=MarcaBase.ORIGEN_SEED)
        marca.tipo = MarcaBase.PRODUCCION
        with self.assertRaises(ValueError):
            marca.save()

    def test_marcar_produccion(self):
        nombre = proteccion.identificador_para_confirmar()
        call_command('inicializar_soltat', 'marcar-produccion', '--base', nombre, stdout=StringIO())
        self.assertEqual(MarcaBase.objects.get().tipo, MarcaBase.PRODUCCION)
        salida = StringIO()
        call_command('inicializar_soltat', 'marcar-produccion', '--base', nombre, stdout=salida)
        self.assertIn('ya estaba marcada', salida.getvalue())
        with self.assertRaises(CommandError):
            cargar_demo()

    def test_una_base_demo_nunca_pasa_a_produccion(self):
        cargar_demo()
        with self.assertRaisesMessage(CommandError, 'DEMO'):
            call_command('inicializar_soltat', 'marcar-produccion', '--base',
                         proteccion.identificador_para_confirmar(), stdout=StringIO())
        self.assertEqual(MarcaBase.objects.get().tipo, MarcaBase.DEMO)

    def test_no_marca_produccion_con_usuarios_demo(self):
        cargar_demo()
        MarcaBase.objects.all().delete()
        with self.assertRaisesMessage(CommandError, 'usuarios de demostración'):
            call_command('inicializar_soltat', 'marcar-produccion', '--base',
                         proteccion.identificador_para_confirmar(), stdout=StringIO())
        self.assertFalse(MarcaBase.objects.exists())


@override_settings(SOLTAT_ENTORNO='pruebas')
class ResetTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cargar_demo()

    def assertResetRechazado(self, modificar, texto):
        """Aplica la modificación, comprueba que el reset se niega sin borrar nada y la deshace."""
        with transaction.atomic():
            modificar()
            antes = proteccion.leer_registros()
            with self.assertRaises(CommandError) as ctx:
                seed(reset=True, confirmar=True)
            self.assertIn(texto, str(ctx.exception))
            self.assertEqual(proteccion.leer_registros(), antes, 'El reset rechazado no debe borrar nada')
            transaction.set_rollback(True)

    def test_reset_exige_confirmar(self):
        with self.assertRaisesMessage(CommandError, '--confirmar'):
            seed(reset=True)

    def test_reset_con_datos_intactos_borra_solo_el_manifiesto_y_recarga(self):
        salida = seed(reset=True, confirmar=True)
        self.assertIn('Se borran solo los datos del manifiesto', salida)
        marca = MarcaBase.objects.get()
        self.assertEqual(proteccion.problemas_para_reset(marca.manifiesto), [])
        self.assertEqual(len(marca.manifiesto['registros']['turnos']), Turno.objects.count())

    def _turno(self, estado):
        return Turno.objects.filter(estado=estado, rampa__isnull=False).order_by('pk').first()

    def test_altas_bajas_y_modificaciones_impiden_el_reset(self):
        confirmado, en_playa = self._turno(EstadoTurno.CONFIRMADO), self._turno(EstadoTurno.EN_PLAYA)
        casos = {
            'ingreso registrado en un turno de demo': (
                lambda: Turno.objects.filter(pk=confirmado.pk).update(
                    estado=EstadoTurno.EN_PLAYA, hora_arribo_playa=timezone.now()), 'turnos'),
            'pesaje modificado': (
                lambda: RegistroOperador.objects.filter(pk=RegistroOperador.objects.first().pk).update(peso_real=F('peso_real') + 1),
                'pesajes'),
            'pesaje nuevo': (
                lambda: RegistroOperador.objects.create(turno=en_playa, operador_id=RegistroOperador.objects.first().operador_id,
                                                        peso_acordado=1, peso_real=1, corte_tabaco='BAJERA'), 'pesajes'),
            'comprobante modificado': (
                lambda: Comprobante.objects.filter(pk=Comprobante.objects.first().pk).update(precio=F('precio') + 1),
                'comprobantes'),
            'comprobante borrado': (lambda: Comprobante.objects.first().delete(), 'comprobantes'),
            'ocupación borrada': (lambda: OcupacionRampa.objects.filter(turno=confirmado).first().delete(), 'ocupaciones'),
            'ocupación nueva': (
                lambda: OcupacionRampa.objects.create(turno=confirmado, rampa=confirmado.rampa,
                                                      fecha=confirmado.fecha_entrega, inicio=time(21, 30)), 'ocupaciones'),
            'turno nuevo del piloto con usuarios demo': (
                lambda: crear_turno_manual('SLT-PILOTO-0001', 'AB123CD', False), 'turnos'),
            'turno de demo borrado': (lambda: Turno.objects.filter(estado=EstadoTurno.PENDIENTE).first().delete(), 'turnos'),
            'cupo modificado': (lambda: CupoProductor.objects.filter(pk=CupoProductor.objects.first().pk).update(cupo_maximo=1), 'cupos'),
            'cupo nuevo': (
                lambda: CupoProductor.objects.create(productor=Productor.objects.get(username='productor3'),
                                                     recorredor_id=CupoProductor.objects.first().recorredor_id,
                                                     cupo_maximo=10), 'cupos'),
            'empresa reconfigurada': (lambda: EmpresaAcopio.objects.filter(username='massalin').update(capacidad_diaria_kg=210_000), 'empresas'),
            'reparto de rampas cambiado': (
                lambda: Rampa.objects.get(numero=1).empresas.remove(EmpresaAcopio.objects.get(username='massalin')), 'rampas'),
            'permiso asignado a un usuario': (
                lambda: Productor.objects.get(username='productor').user_permissions.add(Permission.objects.first()),
                'permisos_usuarios'),
        }
        self.assertIsNotNone(confirmado)
        self.assertIsNotNone(en_playa)
        for nombre, (modificar, tabla) in casos.items():
            with self.subTest(caso=nombre):
                self.assertResetRechazado(modificar, tabla)

    def test_manifiesto_alterado_impide_el_reset(self):
        def alterar():
            marca = MarcaBase.objects.get()
            datos = marca.manifiesto
            datos['registros']['turnos'].popitem()
            MarcaBase.objects.filter(pk=marca.pk).update(manifiesto=datos)
        self.assertResetRechazado(alterar, 'alterado')

    def test_cancelacion_automatica_por_ausencia_se_tolera(self):
        cancelados = services.cancelar_turnos_vencidos()
        self.assertGreater(cancelados, 0, 'seed_data crea confirmados vencidos (no se presentó)')
        self.assertEqual(proteccion.problemas_para_reset(MarcaBase.objects.get().manifiesto), [])
        seed(reset=True, confirmar=True)

    def test_ausencia_con_otro_cambio_no_se_tolera(self):
        def ausencia_y_cambio():
            services.cancelar_turnos_vencidos()
            Turno.objects.filter(cancelado_por_ausencia=True).update(kilos_estimados=F('kilos_estimados') + 1)
        self.assertResetRechazado(ausencia_y_cambio, 'turnos')

    def test_el_clima_guardado_no_bloquea(self):
        Turno.objects.filter(pk=self._turno(EstadoTurno.CONFIRMADO).pk).update(
            clima_datos={'temperatura': 25}, clima_actualizado_el=timezone.now())
        self.assertEqual(proteccion.problemas_para_reset(MarcaBase.objects.get().manifiesto), [])


@override_settings(SOLTAT_ENTORNO='pruebas')
class AdopcionTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        # Base con datos de seed_data pero sin marca: como el db.sqlite3 actual.
        cargar_demo()
        MarcaBase.objects.all().delete()

    def test_auditoria_no_escribe_nada(self):
        antes = proteccion.leer_registros()
        salida = adoptar()
        self.assertIn('Todos los registros se identifican como datos de demostración', salida)
        self.assertIn('--confirmar ', salida)
        self.assertFalse(MarcaBase.objects.exists())
        self.assertEqual(proteccion.leer_registros(), antes)

    def test_confirmacion_crea_solo_la_marca(self):
        antes = proteccion.leer_registros()
        codigo = proteccion.auditar_adopcion().codigo
        self.assertIn('Base adoptada', adoptar(confirmar=codigo))
        marca = MarcaBase.objects.get()
        self.assertEqual((marca.tipo, marca.origen, marca.codigo_confirmacion), (MarcaBase.DEMO, MarcaBase.ORIGEN_ADOPCION, codigo))
        self.assertEqual(proteccion.leer_registros(), antes, 'La adopción no modifica ningún registro')
        self.assertEqual(marca.manifiesto['registros'], antes)
        self.assertEqual(proteccion.problemas_para_reset(marca.manifiesto), [])

    def test_codigo_de_una_auditoria_anterior_se_rechaza(self):
        codigo = proteccion.auditar_adopcion().codigo
        Turno.objects.filter(pk=Turno.objects.first().pk).update(kilos_estimados=F('kilos_estimados') + 1)
        with self.assertRaisesMessage(CommandError, 'cambió desde la auditoría'):
            adoptar(confirmar=codigo)
        self.assertFalse(MarcaBase.objects.exists())

    def test_turnos_manuales_quedan_dudosos_y_nunca_se_incluyen_solos(self):
        con_fecha = crear_turno_manual('SLT-20261124-5DE0', 'GHGJ', True)
        sin_fecha = crear_turno_manual('SLT-20261126-7496', 'HKGRFJHHJBJJNK', False)
        auditoria = proteccion.auditar_adopcion()
        self.assertEqual(sorted(d['clave'] for d in auditoria.dudosos), sorted([con_fecha.codigo, sin_fecha.codigo]))
        self.assertFalse(auditoria.adoptable)
        detalle = '\n'.join(l for d in auditoria.dudosos for l in d['detalle'])
        self.assertIn("patente 'GHGJ'", detalle)
        self.assertIn('pendiente pero tiene fecha', detalle)

        with self.assertRaisesMessage(CommandError, 'no se puede adoptar'):
            adoptar()
        # Ni con el código de la auditoría se incorporan sin nombrarlos.
        with self.assertRaises(CommandError):
            adoptar(confirmar=auditoria.codigo)
        # Incluir solo uno tampoco alcanza.
        solo_uno = proteccion.auditar_adopcion([con_fecha.codigo])
        with self.assertRaises(CommandError):
            adoptar(incluir_registros=con_fecha.codigo, confirmar=solo_uno.codigo)
        self.assertFalse(MarcaBase.objects.exists())

        ambos = f'{con_fecha.codigo},{sin_fecha.codigo}'
        codigo = proteccion.auditar_adopcion(ambos.split(',')).codigo
        adoptar(incluir_registros=ambos, confirmar=codigo)
        turnos = MarcaBase.objects.get().manifiesto['registros']['turnos']
        self.assertIn(str(con_fecha.pk), turnos)
        self.assertIn(str(sin_fecha.pk), turnos)

    def test_el_informe_detalla_los_dudosos(self):
        crear_turno_manual('SLT-20261124-5DE0', 'GHGJ', True)
        salida = StringIO()
        with self.assertRaises(CommandError):
            call_command('seed_data', adoptar_base_existente=True, base=proteccion.identificador_para_confirmar(), stdout=salida)
        texto = salida.getvalue()
        self.assertIn('REGISTROS DUDOSOS (1)', texto)
        self.assertIn('[NO incluido] Turno SLT-20261124-5DE0', texto)
        self.assertIn('ingreso: no, pesaje: no, comprobante: no', texto)

    def test_nombre_de_base_equivocado_se_rechaza(self):
        codigo = proteccion.auditar_adopcion().codigo
        with self.assertRaisesMessage(CommandError, 'nombre exacto de la base'):
            seed(adoptar_base_existente=True, base='otra_base', confirmar=codigo)
        self.assertFalse(MarcaBase.objects.exists())

    def test_registro_incluido_que_no_es_dudoso_se_rechaza(self):
        auditoria = proteccion.auditar_adopcion(['SLT-NO-EXISTE'])
        self.assertEqual(auditoria.no_reconocidos, ['SLT-NO-EXISTE'])
        self.assertFalse(auditoria.adoptable)

    def test_usuario_real_bloquea_aunque_se_incluyan_registros(self):
        Productor.objects.create_user(username='juan_real', password='x' * 12, cuit_dni='20999999999')
        auditoria = proteccion.auditar_adopcion()
        self.assertTrue(any('juan_real' in b for b in auditoria.bloqueantes))
        with self.assertRaises(CommandError):
            adoptar(confirmar=auditoria.codigo)
        self.assertFalse(MarcaBase.objects.exists())

    def test_inconsistencias_bloquean(self):
        Comprobante.objects.filter(pk=Comprobante.objects.first().pk).update(peso_real=F('peso_real') + 1)
        self.assertTrue(any('no coinciden' in b for b in proteccion.auditar_adopcion().bloqueantes))


@override_settings(SOLTAT_ENTORNO='pruebas')
class ConcurrenciaProteccionTests(TransactionTestCase):
    """Una escritura de otro proceso durante la confirmación espera al bloqueo y queda detectada."""

    def tearDown(self):
        proteccion._despues_de_bloquear = None

    def test_escritura_concurrente_espera_y_se_detecta_despues(self):
        cargar_demo()
        MarcaBase.objects.all().delete()
        codigo = proteccion.auditar_adopcion().codigo
        turno = Turno.objects.order_by('pk').first()
        kilos_originales = turno.kilos_estimados

        bloqueado, seguir = threading.Event(), threading.Event()
        tiempos, errores = {}, []

        def pausa():
            bloqueado.set()
            seguir.wait(15)

        proteccion._despues_de_bloquear = pausa

        def confirmar_adopcion():
            try:
                adoptar(confirmar=codigo)
                tiempos['adopcion'] = reloj.monotonic()
            except Exception as error:  # pragma: no cover - se informa en el assert
                errores.append(error)
            finally:
                connection.close()

        def escribir():
            try:
                Turno.objects.filter(pk=turno.pk).update(kilos_estimados=F('kilos_estimados') + 1)
                tiempos['escritura'] = reloj.monotonic()
            except Exception as error:  # pragma: no cover
                errores.append(error)
            finally:
                connection.close()

        hilo_a = threading.Thread(target=confirmar_adopcion)
        hilo_a.start()
        self.assertTrue(bloqueado.wait(15), 'La adopción no llegó a tomar el bloqueo')
        proteccion._despues_de_bloquear = None
        hilo_b = threading.Thread(target=escribir)
        hilo_b.start()
        reloj.sleep(0.8)
        self.assertNotIn('escritura', tiempos, 'La escritura concurrente no debe avanzar mientras dura el bloqueo')
        seguir.set()
        hilo_a.join(30)
        hilo_b.join(30)
        self.assertEqual(errores, [])
        self.assertLess(tiempos['adopcion'], tiempos['escritura'])

        marca = MarcaBase.objects.get()
        self.assertEqual(marca.manifiesto['registros']['turnos'][str(turno.pk)]['kilos_estimados'], kilos_originales)
        problemas = proteccion.problemas_para_reset(marca.manifiesto)
        self.assertTrue(any(p.startswith('turnos:') and 'modificado' in p for p in problemas), problemas)
