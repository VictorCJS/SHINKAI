from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from django.db import models, transaction
from django.db.models import F
from decimal import Decimal, ROUND_UP
from urllib.parse import urlencode
from django.urls import reverse
import unicodedata
import secrets
from pathlib import Path
from django.core.validators import RegexValidator

ALFABETO_CODIGO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generar_codigo_pedido():
    return "".join(secrets.choice(ALFABETO_CODIGO) for _ in range(8))


def clave_normalizada(texto):
    """Para comparar nombres sin importar mayúsculas, acentos ni espacios extra."""
    texto = unicodedata.normalize("NFD", " ".join((texto or "").split()).lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


NOMBRES_ENTIDADES = [
    "Aguascalientes", "Baja California", "Baja California Sur", "Campeche",
    "Chiapas", "Chihuahua", "Ciudad de México", "Coahuila", "Colima", "Durango",
    "Estado de México", "Guanajuato", "Guerrero", "Hidalgo", "Jalisco", "Michoacán",
    "Morelos", "Nayarit", "Nuevo León", "Oaxaca", "Puebla", "Querétaro",
    "Quintana Roo", "San Luis Potosí", "Sinaloa", "Sonora", "Tabasco", "Tamaulipas",
    "Tlaxcala", "Veracruz", "Yucatán", "Zacatecas",
]
ENTIDADES = [(n, n) for n in NOMBRES_ENTIDADES]


def armar_direccion(calle, colonia, codigo_postal, ciudad, entidad, referencia=""):
    lineas = [calle, f"Col. {colonia}, CP {codigo_postal}", f"{ciudad}, {entidad}"]
    if referencia:
        lineas.append(f"Ref.: {referencia}")
    return "\n".join(lineas)


def validar_enlace(valor):
    """Solo se permiten direcciones del propio sitio (/...) o http(s)://..."""
    if not valor:
        return
    propio = valor.startswith("/") and not valor.startswith("//")
    externo = valor.startswith(("http://", "https://"))
    if not (propio or externo):
        raise ValidationError("Usa una dirección que empiece con / (de tu sitio) o con https://")


class Categoria(models.Model):
    nombre = models.CharField(max_length=100)
    padre = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="subcategorias"
    )

    class Meta:
        verbose_name_plural = "categorías"
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.padre.nombre} › {self.nombre}" if self.padre_id else self.nombre

    def clean(self):
        if self.padre_id:
            if self.padre_id == self.pk:
                raise ValidationError("Una categoría no puede pertenecer a sí misma.")
            if self.padre.padre_id:
                raise ValidationError("Solo se permiten dos niveles: categoría y subcategoría.")
            if self.pk and self.subcategorias.exists():
                raise ValidationError("Esta categoría ya tiene subcategorías y no puede ser subcategoría.")
        repetida = Categoria.objects.filter(padre=self.padre, nombre__iexact=self.nombre)
        if self.pk:
            repetida = repetida.exclude(pk=self.pk)
        if repetida.exists():
            raise ValidationError("Ya existe una categoría con ese nombre en este nivel.")


class Franquicia(models.Model):
    nombre = models.CharField(max_length=100)

    class Meta:
        verbose_name_plural = "franquicias"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def clean(self):
        self.nombre = " ".join(self.nombre.split())
        for otra in Franquicia.objects.exclude(pk=self.pk):
            if clave_normalizada(otra.nombre) == clave_normalizada(self.nombre):
                raise ValidationError(f"Ya existe una franquicia llamada «{otra.nombre}».")


class TipoProducto(models.Model):
    nombre = models.CharField(max_length=100)

    class Submenu(models.TextChoices):
        FRANQUICIAS = "franquicias", "Franquicias"
        LINEAS = "lineas", "Líneas y marcas"
        AMBAS = "ambas", "Líneas y franquicias"

    submenu = models.CharField(
        max_length=20, choices=Submenu.choices, default=Submenu.FRANQUICIAS
    )

    class Meta:
        verbose_name = "tipo de producto"
        verbose_name_plural = "tipos de producto"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def clean(self):
        self.nombre = " ".join(self.nombre.split())
        for otra in TipoProducto.objects.exclude(pk=self.pk):
            if clave_normalizada(otra.nombre) == clave_normalizada(self.nombre):
                raise ValidationError(f"Ya existe un tipo llamado «{otra.nombre}».")


class Linea(models.Model):
    """Línea o formato del producto: Nendoroid, Pop Up Parade, 30 Aniversario…"""
    nombre = models.CharField(max_length=100)
    tipo = models.ForeignKey(
        "TipoProducto",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="lineas",
        help_text="Tipo de producto al que pertenece esta línea (Figuras, TCG…).",
    )
    franquicia = models.ForeignKey(
        "Franquicia",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="lineas",
        help_text="Déjalo vacío si la línea abarca varias franquicias (ej. Nendoroid).",
    )

    class Meta:
        verbose_name = "línea"
        verbose_name_plural = "líneas"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def clean(self):
        self.nombre = " ".join(self.nombre.split())
        clave = clave_normalizada(self.nombre)
        for nombre in Linea.objects.exclude(pk=self.pk).values_list("nombre", flat=True):
            if clave_normalizada(nombre) == clave:
                raise ValidationError(f"Ya existe una línea llamada «{nombre}».")


class Condicion(models.Model):
    """Estado del producto, definido para cada tipo (Nuevo/Usado, Gradeado/Raw/Sellado/Dañado…)."""
    tipo = models.ForeignKey(
        TipoProducto, on_delete=models.CASCADE, related_name="condiciones"
    )
    nombre = models.CharField(max_length=60)

    class Meta:
        verbose_name = "estado"
        verbose_name_plural = "estados"
        ordering = ["tipo__nombre", "nombre"]
        constraints = [
            models.UniqueConstraint(fields=["tipo", "nombre"], name="condicion_unica_por_tipo"),
        ]

    def __str__(self):
        return f"{self.tipo} · {self.nombre}"

    def clean(self):
        self.nombre = " ".join(self.nombre.split())
        if not self.tipo_id:
            return
        for otra in Condicion.objects.filter(tipo_id=self.tipo_id).exclude(pk=self.pk):
            if clave_normalizada(otra.nombre) == clave_normalizada(self.nombre):
                raise ValidationError(f"«{self.tipo}» ya tiene un estado llamado «{otra.nombre}».")


class Producto(models.Model):
    categoria = models.ForeignKey(
        Categoria, null=True, blank=True, on_delete=models.PROTECT, related_name="productos"
    )  # antigua: se eliminará en la limpieza
    franquicia = models.ForeignKey(
        Franquicia, null=True, blank=True, on_delete=models.PROTECT, related_name="productos"
    )
    tipo = models.ForeignKey(
        TipoProducto, null=True, blank=True, on_delete=models.PROTECT, related_name="productos"
    )
    linea = models.ForeignKey(
        Linea, null=True, blank=True, on_delete=models.PROTECT, related_name="productos"
    )
    condicion = models.ForeignKey(
        Condicion, null=True, blank=True, on_delete=models.PROTECT, related_name="productos"
    )
    detalle_condicion = models.CharField(
        max_length=120, blank=True,
        help_text="Para gradeadas: calificadora y nota (ej. PSA 10). Para usadas: estado (ej. ligero desgaste).",
    )
    codigo_barras = models.CharField(
        "Código de barras", max_length=50, unique=True, null=True, blank=True,
        help_text="Escanéalo con el lector o escríbelo. Si lo dejas vacío se genera uno interno.",
    )
    es_preventa = models.BooleanField("Es preventa", default=False)
    fecha_llegada = models.DateField("Llegada estimada", null=True, blank=True)
    porcentaje_anticipo = models.PositiveIntegerField(
        "Anticipo (%)", default=30,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Porcentaje que paga el cliente hoy para apartar.",
    )

    class Presentacion(models.TextChoices):
        CARTA = "carta", "Carta suelta"
        BOOSTER = "booster", "Sobre"
        CAJA = "caja", "Caja / Booster Box"
        ETB = "etb", "Elite Trainer Box"
        OTRO = "otro", "Otro sellado"

    presentacion = models.CharField(
        max_length=10, choices=Presentacion.choices, blank=True,
        help_text="Solo para TCG.",
    )
    nombre = models.CharField(max_length=200)
    descripcion = models.TextField(blank=True)
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    precio_oferta = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )

    oferta_hasta = models.DateField(null=True, blank=True)
    stock = models.PositiveIntegerField(default=0)
    imagen = models.ImageField(upload_to="productos/", blank=True)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Idioma(models.TextChoices):
        INGLES = "en", "Inglés (EE. UU.)"
        JAPONES = "jp", "Japonés"
        ESPANOL = "es", "Español"
        COREANO = "ko", "Coreano"
        CHINO = "zh", "Chino"
        OTRO = "otro", "Otro"

    idioma = models.CharField(
        "Idioma", max_length=5, choices=Idioma.choices, blank=True,
        help_text="Solo para TCG.",
    )

    def __str__(self):
        return self.nombre

    @property
    def agotado(self):
        return self.stock <= 0

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # Sin código de fábrica, se le asigna uno interno (SS + número del producto).
        if not self.codigo_barras:
            codigo = f"SS{self.pk:06d}"
            if not Producto.objects.filter(codigo_barras=codigo).exists():
                self.codigo_barras = codigo
                super().save(update_fields=["codigo_barras"])

    @property
    def en_oferta(self):
        if self.precio_oferta is None or self.precio_oferta >= self.precio:
            return False
        return self.oferta_hasta is None or timezone.localdate() <= self.oferta_hasta

    @property
    def precio_final(self):
        return self.precio_oferta if self.en_oferta else self.precio

    @property
    def descuento_porcentaje(self):
        if not self.en_oferta or self.precio <= 0:
            return 0
        return int(round((1 - self.precio_oferta / self.precio) * 100))


class ProductoImagen(models.Model):
    producto = models.ForeignKey(
        Producto, on_delete=models.CASCADE, related_name="imagenes"
    )
    imagen = models.ImageField(upload_to="productos/")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "foto adicional"
        verbose_name_plural = "fotos adicionales"
        ordering = ["id"]


class Banner(models.Model):
    titulo = models.CharField(max_length=120, blank=True)
    subtitulo = models.CharField(max_length=200, blank=True)
    imagen = models.ImageField(upload_to="banners/")
    enlace = models.CharField(
        max_length=300, blank=True, validators=[validar_enlace],
        help_text="Opcional. Ejemplo: /?categoria=3 o https://...",
    )
    orden = models.PositiveSmallIntegerField(
        default=0, help_text="Los números menores salen primero."
    )
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "-id"]

    def __str__(self):
        return self.titulo or f"Banner #{self.pk}"


def comision_mercadopago(monto):
    """Cargo que se suma al monto para que, tras la comisión de Mercado Pago, te llegue el monto completo."""
    pct = Decimal(str(getattr(settings, "MP_COMISION_PCT", 0)))
    fija = Decimal(str(getattr(settings, "MP_COMISION_FIJA", 0)))
    iva = Decimal(str(getattr(settings, "MP_COMISION_IVA", 0)))
    monto = Decimal(monto)
    if monto <= 0 or (pct <= 0 and fija <= 0):
        return Decimal("0.00")
    factor = 1 + iva
    p = pct / 100 * factor
    f = fija * factor
    a_cobrar = (monto + f) / (1 - p)
    return (a_cobrar - monto).quantize(Decimal("0.01"), rounding=ROUND_UP)


class Pedido(models.Model):
    class Canal(models.TextChoices):
        ONLINE = "online", "Online"
        FISICO = "fisico", "Físico"

    canal = models.CharField(max_length=10, choices=Canal.choices, default=Canal.ONLINE)
    metodo_pago = models.CharField(max_length=20, blank=True)

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente de pago"
        PAGADO = "pagado", "Pagado, por enviar"
        ENVIADO = "enviado", "Enviado"
        EN_TRANSITO = "en_transito", "En tránsito"
        ENTREGADO = "entregado", "Entregado"
        CANCELADO = "cancelado", "Cancelado"
        POR_VERIFICAR = "por_verificar", "Transferencia por verificar"
        ANTICIPO_PAGADO = "anticipo_pagado", "Preventa: anticipo pagado"
        SALDO_PENDIENTE = "saldo_pendiente", "Preventa: falta pagar el resto"

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.PROTECT, related_name="pedidos",
    )
    nombre = models.CharField(max_length=200)
    direccion = models.TextField()
    codigo_postal = models.CharField(max_length=5, blank=True)
    entidad = models.CharField(max_length=60, choices=ENTIDADES, blank=True)
    ciudad = models.CharField(max_length=100, blank=True)
    colonia = models.CharField(max_length=120, blank=True)
    calle = models.CharField(max_length=200, blank=True)
    referencia = models.CharField(max_length=250, blank=True)
    email = models.EmailField(blank=True)
    telefono = models.CharField(max_length=30)
    total = models.DecimalField(max_digits=10, decimal_places=2)
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.PENDIENTE)
    creado = models.DateTimeField(auto_now_add=True)
    pago_id = models.CharField(max_length=64, blank=True)
    mp_order_id = models.CharField(max_length=64, blank=True)
    numero_guia = models.CharField(max_length=100, blank=True)
    cancelacion_solicitada = models.BooleanField(default=False)
    referencia_pago = models.CharField(max_length=100, blank=True)
    monto_recibido = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    codigo = models.CharField(max_length=8, unique=True, null=True, blank=True, editable=False)
    codigo_promo = models.CharField(max_length=30, blank=True)
    descuento = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    comision = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    es_preventa = models.BooleanField(default=False)
    porcentaje_anticipo = models.PositiveIntegerField(default=100)
    monto_pagado = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    fecha_llegada = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-creado"]

    def __str__(self):
        return f"Pedido #{self.pk} - {self.usuario or self.nombre}"

    def save(self, *args, **kwargs):
        if not self.codigo:
            codigo = generar_codigo_pedido()
            while Pedido.objects.filter(codigo=codigo).exists():
                codigo = generar_codigo_pedido()
            self.codigo = codigo
        super().save(*args, **kwargs)

    @property
    def codigo_legible(self):
        return f"{self.codigo[:4]}-{self.codigo[4:]}" if self.codigo else ""

    def cancelar(self):
        """Cancela el pedido y devuelve el stock. No hace nada si ya estaba cancelado."""
        if self.estado == self.Estado.CANCELADO:
            return False
        with transaction.atomic():
            for item in self.items.all():
                if item.producto_id:
                    Producto.objects.filter(pk=item.producto_id).update(
                        stock=F("stock") + item.cantidad
                    )
            if self.codigo_promo:
                CodigoPromo.objects.filter(codigo=self.codigo_promo, usos__gt=0).update(
                    usos=F("usos") - 1
                )
            self.estado = self.Estado.CANCELADO
            self.save(update_fields=["estado"])
        return True

    @property
    def puede_cancelar(self):
        return self.estado == self.Estado.PENDIENTE

    @property
    def puede_editar_envio(self):
        return self.estado in (
            self.Estado.PENDIENTE, self.Estado.POR_VERIFICAR, self.Estado.PAGADO,
            self.Estado.ANTICIPO_PAGADO, self.Estado.SALDO_PENDIENTE,
        )

    @property
    def puede_solicitar_cancelacion(self):
        return self.estado == self.Estado.PAGADO and not self.cancelacion_solicitada

    @property
    def cambio(self):
        if self.monto_recibido is None:
            return None
        return self.monto_recibido - self.total

    @property
    def subtotal_antes_descuento(self):
        return self.total + self.descuento

    @property
    def base_cobro(self):
        """Lo que se cobra ahora: el anticipo si es preventa, o el total."""
        return getattr(self, "monto_a_cobrar", self.total)

    @property
    def comision_mp(self):
        return comision_mercadopago(self.base_cobro)

    @property
    def total_mp(self):
        return self.base_cobro + self.comision_mp

    @property
    def anticipo(self):
        """Lo que se cobra hoy: el % del total, redondeado hacia arriba."""
        return (self.total * Decimal(self.porcentaje_anticipo) / Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_UP)

    @property
    def monto_a_cobrar(self):
        """Lo que toca pagar ahora (sin comisión): total, anticipo o saldo."""
        if not self.es_preventa:
            return self.total
        if self.monto_pagado <= 0:
            return min(self.anticipo, self.total)
        return max(self.total - self.monto_pagado, Decimal("0"))

    @property
    def resta_por_pagar(self):
        """Lo que faltará después del pago que toca ahora."""
        return max(self.total - self.monto_pagado - (self.monto_a_cobrar if self.monto_pagado <= 0 else 0),
                   Decimal("0")) if self.es_preventa else Decimal("0")

    def aplicar_pago(self, monto):
        """Suma un pago y deja el estado correcto (anticipo pagado o pagado)."""
        self.monto_pagado = (self.monto_pagado or Decimal("0")) + Decimal(monto)
        if self.es_preventa and self.monto_pagado < self.total:
            self.estado = self.Estado.ANTICIPO_PAGADO
        else:
            self.estado = self.Estado.PAGADO


class PedidoItem(models.Model):
    pedido = models.ForeignKey(
        Pedido, on_delete=models.CASCADE, related_name="items"
    )
    producto = models.ForeignKey(
        Producto, on_delete=models.SET_NULL, null=True, blank=True
    )
    nombre = models.CharField(max_length=200)
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    cantidad = models.PositiveIntegerField()

    def __str__(self):
        return f"{self.cantidad} x {self.nombre}"

    @property
    def subtotal(self):
        return self.precio * self.cantidad


def registrar_venta_fisica(
        lineas, metodo_pago="", usuario=None, cliente="",
        monto_recibido=None, referencia="", codigo_promo="",
):
    """lineas = [(producto_id, cantidad, precio_o_None), ...]

    Si el precio es None se usa el precio actual del producto.
    Si algo falla, se lanza ValidationError y no se guarda nada.
    """
    if not lineas:
        raise ValidationError("No agregaste ningún producto.")

    with transaction.atomic():
        pedido = Pedido.objects.create(
            usuario=usuario,
            canal=Pedido.Canal.FISICO,
            metodo_pago=metodo_pago,
            nombre=cliente or "Venta física",
            direccion="Venta en mostrador",
            total=0,
            estado=Pedido.Estado.ENTREGADO,
            referencia_pago=referencia if metodo_pago == "transferencia" else "",
        )
        total = Decimal("0")

        for producto_id, cantidad, precio in lineas:
            if cantidad < 1:
                raise ValidationError("La cantidad debe ser de al menos 1.")
            try:
                p = Producto.objects.select_for_update().get(pk=producto_id)
            except Producto.DoesNotExist:
                raise ValidationError("Uno de los productos ya no existe.")
            if p.stock < cantidad:
                raise ValidationError(f"Solo quedan {p.stock} de {p.nombre}.")

            precio = p.precio_final if precio is None else Decimal(str(precio))
            if precio < 0:
                raise ValidationError("El precio no puede ser negativo.")

            p.stock -= cantidad
            p.save(update_fields=["stock"])
            PedidoItem.objects.create(
                pedido=pedido, producto=p, nombre=p.nombre,
                precio=precio, cantidad=cantidad,
            )
            total += precio * cantidad

        descuento = Decimal("0")
        codigo_usado = ""
        if codigo_promo:
            promo = CodigoPromo.objects.select_for_update().filter(
                codigo=codigo_promo.strip().upper().replace(" ", "")
            ).first()
            if not promo:
                raise ValidationError("Ese código no existe.")
            ok, motivo = promo.validar(total)
            if not ok:
                raise ValidationError(motivo)
            descuento = promo.calcular(total)
            codigo_usado = promo.codigo
            CodigoPromo.objects.filter(pk=promo.pk).update(usos=F("usos") + 1)

        total_final = total - descuento

        if metodo_pago == "efectivo":
            if monto_recibido is not None and monto_recibido < total_final:
                raise ValidationError("El monto recibido es menor al total.")
            pedido.monto_recibido = monto_recibido if monto_recibido is not None else total_final

        pedido.total = total_final
        pedido.descuento = descuento
        pedido.codigo_promo = codigo_usado
        pedido.save(update_fields=["total", "monto_recibido", "descuento", "codigo_promo"])
    return pedido


class Direccion(models.Model):
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="direcciones"
    )
    alias = models.CharField(max_length=60, blank=True)  # Casa, Trabajo…
    nombre = models.CharField(max_length=200)
    telefono = models.CharField(max_length=30)
    codigo_postal = models.CharField(max_length=5)
    entidad = models.CharField(max_length=60, choices=ENTIDADES)
    ciudad = models.CharField(max_length=100)
    colonia = models.CharField(max_length=120)
    calle = models.CharField(max_length=200)
    referencia = models.CharField(max_length=250, blank=True)
    principal = models.BooleanField(default=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "dirección"
        verbose_name_plural = "direcciones"
        ordering = ["-principal", "-creado"]

    def __str__(self):
        etiqueta = self.alias or self.calle
        return f"{etiqueta} · Col. {self.colonia}, CP {self.codigo_postal}"

    @property
    def texto(self):
        return armar_direccion(
            self.calle, self.colonia, self.codigo_postal,
            self.ciudad, self.entidad, self.referencia,
        )

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # Solo una dirección puede ser la principal.
        if self.principal:
            Direccion.objects.filter(usuario=self.usuario).exclude(pk=self.pk).update(principal=False)


class Cotizacion(models.Model):
    nombre = models.CharField("Tu nombre", max_length=120)
    email = models.EmailField("Correo", blank=True)
    telefono = models.CharField("Teléfono o WhatsApp", max_length=30, blank=True)
    producto = models.CharField("Producto que buscas", max_length=200)
    descripcion = models.TextField(
        "Descripción",
        help_text="Personaje, línea, tamaño, condición, presupuesto… lo que nos ayude a encontrarlo.",
    )
    atendida = models.BooleanField(default=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "cotización"
        verbose_name_plural = "cotizaciones"
        ordering = ["atendida", "-creado"]

    def __str__(self):
        return f"{self.producto} · {self.nombre}"


class Noticia(models.Model):
    titulo = models.CharField(max_length=150)
    contenido = models.TextField(help_text="Descripción del evento o la noticia")
    imagen = models.ImageField(upload_to="noticias/", blank=True)
    fecha_evento = models.DateField(null=True, blank=True, help_text="Si es una convención, ¿cuándo es?")
    lugar = models.CharField(max_length=150, blank=True)
    enlace = models.URLField(blank=True, help_text="Link a la convención, boletos o redes")
    publicada = models.BooleanField(default=True)
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creada"]

    def __str__(self):
        return self.titulo


class Nosotros(models.Model):
    """Una sola fila con el texto de la página Nosotros."""
    titulo = models.CharField(max_length=100, default="Nosotros")
    texto = models.TextField(blank=True, help_text="Escribe como quieras; los saltos de línea se respetan")

    @classmethod
    def cargar(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return self.titulo


class FotoNosotros(models.Model):
    imagen = models.ImageField(upload_to="nosotros/")
    pie = models.CharField(max_length=150, blank=True)
    orden = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["orden", "id"]


class ProductoVisto(models.Model):
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="vistos"
    )
    producto = models.ForeignKey(Producto, on_delete=models.CASCADE, related_name="+")
    visto = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-visto"]
        constraints = [
            models.UniqueConstraint(fields=["usuario", "producto"], name="visto_unico_por_usuario"),
        ]


class CodigoPromo(models.Model):
    class Tipo(models.TextChoices):
        PORCENTAJE = "pct", "Porcentaje (%)"
        MONTO = "monto", "Monto fijo ($)"

    codigo = models.CharField("Código", max_length=30, unique=True)
    tipo = models.CharField("Tipo de descuento", max_length=10, choices=Tipo.choices, default=Tipo.PORCENTAJE)
    valor = models.DecimalField("Valor", max_digits=10, decimal_places=2,
                                help_text="Si es porcentaje: 10 = 10%. Si es monto: pesos.")
    minimo_compra = models.DecimalField("Compra mínima ($)", max_digits=10, decimal_places=2, default=0)
    usos_maximos = models.PositiveIntegerField("Usos máximos", null=True, blank=True, help_text="Vacío = sin límite.")
    usos = models.PositiveIntegerField("Veces usado", default=0, editable=False)
    inicia = models.DateTimeField("Empieza", null=True, blank=True)
    vence = models.DateTimeField("Vence", null=True, blank=True)
    activo = models.BooleanField("Activo", default=True)
    creado = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-creado"]

    def __str__(self):
        return self.codigo

    def save(self, *args, **kwargs):
        self.codigo = (self.codigo or "").strip().upper()
        super().save(*args, **kwargs)

    def clean(self):
        if self.valor is None:
            return
        if self.valor <= 0:
            raise ValidationError({"valor": "Debe ser mayor a 0."})
        if self.tipo == self.Tipo.PORCENTAJE and self.valor > 100:
            raise ValidationError({"valor": "Un porcentaje no puede pasar de 100."})
        if self.inicia and self.vence and self.vence <= self.inicia:
            raise ValidationError({"vence": "Debe ser posterior a la fecha de inicio."})

    @property
    def etiqueta_valor(self):
        return f"{self.valor.normalize():f}%" if self.tipo == self.Tipo.PORCENTAJE else f"${self.valor:.2f}"

    def validar(self, subtotal):
        """Devuelve (ok, mensaje)."""
        ahora = timezone.now()
        if not self.activo:
            return False, "Este código no está activo."
        if self.inicia and ahora < self.inicia:
            return False, "Este código todavía no está vigente."
        if self.vence and ahora > self.vence:
            return False, "Este código ya venció."
        if self.usos_maximos is not None and self.usos >= self.usos_maximos:
            return False, "Este código ya alcanzó su límite de usos."
        if subtotal < self.minimo_compra:
            return False, f"Compra mínima de ${self.minimo_compra:.2f} para usar este código."
        return True, ""

    def calcular(self, subtotal):
        """Descuento en pesos, nunca mayor al subtotal."""
        subtotal = Decimal(subtotal)
        if self.tipo == self.Tipo.PORCENTAJE:
            d = (subtotal * self.valor / Decimal("100")).quantize(Decimal("0.01"))
        else:
            d = self.valor
        return min(d, subtotal)


_COLOR_HEX = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Usa un color con formato #RRGGBB, por ejemplo #212529.")


def _rgb(color):
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _oscurecer(color, factor=0.15):
    return "#%02x%02x%02x" % tuple(int(v * (1 - factor)) for v in _rgb(color))


def _texto_sobre(color):
    """Blanco o negro, según cuál se lea mejor encima del color."""
    r, g, b = _rgb(color)
    return "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 160 else "#ffffff"


class ConfigTienda(models.Model):
    """Datos de la tienda que se editan desde el panel (una sola fila)."""

    nombre = models.CharField("Nombre de la tienda", max_length=80, default="Mi tienda")
    eslogan = models.CharField("Eslogan", max_length=160, blank=True)
    logo = models.ImageField("Logo", upload_to="config/", blank=True)
    favicon = models.ImageField(
        "Ícono de la pestaña (cuadrado)", upload_to="config/", blank=True,
        help_text="Opcional. Una imagen cuadrada, por ejemplo de 128 × 128.",
    )
    color_principal = models.CharField(
        "Color principal", max_length=7, default="#212529", validators=[_COLOR_HEX],
        help_text="Encabezado y botones oscuros.",
    )
    color_acento = models.CharField(
        "Color de acento", max_length=7, default="#0d6efd", validators=[_COLOR_HEX],
        help_text="Enlaces y botones destacados.",
    )
    color_encabezado = models.CharField(
        "Color del encabezado", max_length=7, default="#808080",
        validators=[_COLOR_HEX],
        help_text="Barra superior de la tienda. Usa un color medio u oscuro, porque el texto es blanco.",
    )
    correo = models.EmailField("Correo de contacto", blank=True)
    telefono = models.CharField("Teléfono", max_length=30, blank=True)
    whatsapp = models.CharField("WhatsApp (solo números, con lada)", max_length=20, blank=True)
    instagram = models.URLField("Instagram (enlace)", blank=True)
    facebook = models.URLField("Facebook (enlace)", blank=True)
    tiktok = models.URLField("TikTok (enlace)", blank=True)
    direccion = models.CharField("Dirección o punto de entrega", max_length=200, blank=True)

    class Meta:
        verbose_name = "Configuración de la tienda"
        verbose_name_plural = "Configuración de la tienda"

    def __str__(self):
        return self.nombre

    def save(self, *args, **kwargs):
        self.pk = 1  # siempre hay una sola configuración
        super().save(*args, **kwargs)

    @classmethod
    def cargar(cls):
        """Devuelve la configuración; la primera vez la crea con los datos que ya tenías."""
        obj = cls.objects.filter(pk=1).first()
        if obj:
            return obj
        logo_viejo = Path(settings.MEDIA_ROOT) / "logo" / "logo.png"
        obj, _ = cls.objects.get_or_create(pk=1, defaults={
            "nombre": getattr(settings, "TIENDA_NOMBRE", "Mi tienda"),
            "logo": "logo/logo.png" if logo_viejo.exists() else "",
            "instagram": getattr(settings, "INSTAGRAM_URL", ""),
            "facebook": getattr(settings, "FACEBOOK_URL", ""),
            "tiktok": getattr(settings, "TIKTOK_URL", ""),
        })
        return obj

    # Valores calculados para los estilos
    @property
    def rgb_principal(self):
        return "%d, %d, %d" % _rgb(self.color_principal)

    @property
    def principal_oscuro(self):
        return _oscurecer(self.color_principal)

    @property
    def texto_principal(self):
        return _texto_sobre(self.color_principal)

    @property
    def rgb_acento(self):
        return "%d, %d, %d" % _rgb(self.color_acento)

    @property
    def acento_oscuro(self):
        return _oscurecer(self.color_acento)

    @property
    def texto_acento(self):
        return _texto_sobre(self.color_acento)

    @property
    def whatsapp_url(self):
        return f"https://wa.me/{self.whatsapp}" if self.whatsapp else ""

    @property
    def encabezado_oscuro(self):
        return _oscurecer(self.color_encabezado, 0.25)


class CategoriaInicio(models.Model):
    nombre = models.CharField(max_length=60)
    imagen = models.ImageField(upload_to="categorias/", blank=True)
    tipo = models.ForeignKey("TipoProducto", null=True, blank=True, on_delete=models.SET_NULL)
    franquicia = models.ForeignKey("Franquicia", null=True, blank=True, on_delete=models.SET_NULL)
    linea = models.ForeignKey("Linea", null=True, blank=True, on_delete=models.SET_NULL)
    lineas = models.ManyToManyField(
        "Linea", blank=True, related_name="grupos_portada",
        verbose_name="Líneas o marcas que incluye",
    )
    enlace = models.CharField("Enlace manual (opcional)", max_length=300, blank=True)
    orden = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "id"]
        verbose_name = "categoría de portada"
        verbose_name_plural = "categorías de portada"

    def __str__(self):
        return self.nombre

    @property
    def url(self):
        if self.enlace:
            return self.enlace
        if self.pk and self.lineas.exists():
            return reverse("lista_productos") + "?" + urlencode({"grupo": self.pk})
        params = {}
        if self.tipo_id:
            params["tipo"] = self.tipo_id
        if self.franquicia_id:
            params["franquicia"] = self.franquicia_id
        if self.linea_id:
            params["linea"] = self.linea_id
        base = reverse("lista_productos")
        return base + "?" + urlencode(params) if params else base + "?todo=1"