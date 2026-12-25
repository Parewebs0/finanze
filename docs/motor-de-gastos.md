# Motor de gastos: plan y diseño

Objetivo: que Finanze sea la única fuente de verdad sobre ingresos, gastos y
ahorro, y que cualquier asistente conectado por MCP (asesor, inversiones,
presupuestos) razone con las mismas cifras que se ven en la app.

## Qué fallaba

| Problema | Consecuencia |
| --- | --- |
| Todo ingreso contaba como ingreso | Traspasos propios, Bizum de amigos y devoluciones inflaban lo que ganas |
| La cena que adelantas contaba entera | El gasto en restaurantes salía multiplicado |
| Cada movimiento se clasificaba uno a uno | Volver a etiquetar el mismo comercio cada mes |
| Un banco cada vez | Ninguna visión de conjunto |
| Traspasos e inversión contaban como gasto | 50/30/20 y tasa de ahorro sin sentido |
| Los cálculos vivían en la pantalla | Un asistente no podía verlos |

## Principios

1. **Un solo motor, en el backend.** La app y MCP llaman a los mismos casos de uso.
2. **Se cuenta lo que consumes**, no lo que pasa por la cuenta. Los reembolsos
   restan del gasto original, en el mes del gasto.
3. **Todo es explicable.** Cada categoría dice de dónde sale y con qué confianza.
4. **Lo dudoso se pregunta.** Va a una bandeja de revisión, no a las cifras.
5. **Lo que decides manda y se recuerda** por comercio.

## Cómo se procesa un movimiento

1. **Lectura** del texto del banco: tipo (tarjeta, Bizum, transferencia, recibo,
   cajero, devolución), comercio limpio, persona y nota.
2. **Casación**
   - Traspasos propios: pareja entre cuentas, o transferencia a tu nombre.
   - Retrocesiones: anulan la transferencia original.
   - Devoluciones: restan de la compra en el mismo comercio.
   - Gastos compartidos: Bizum que encajan en partes iguales (`total / n`) o
     cuya nota nombra el comercio. Con certeza alta se aplican; si no, se proponen.
3. **Categoría**, por prioridad: decisión tuya, casación, comercio aprendido,
   reglas incluidas, etiqueta de Finanze, sin categorizar.
4. **Mes al que cuenta**: la nómina de fin de mes pertenece al siguiente.

## Cifras

- **Ingresos**: nómina, facturas, intereses y otros. Sin traspasos ni reembolsos.
- **Consumo**: gasto neto de reembolsos, sin traspasos ni inversión.
- **Ahorro** = ingresos − consumo. **Invertido** es la parte ya colocada.
- **Colchón** = efectivo / consumo medio mensual.
- **Invertible** = efectivo − meses de colchón elegidos. Es una cuenta, no un consejo.

## Cuentas que el banco no comparte

Enable Banking solo da cuentas de pago, así que una cuenta remunerada no aparece.
Sus traspasos sí: no cuentan como gasto y permiten calcular un saldo **mínimo**.
Si se indica el saldo real una vez, los traspasos posteriores lo actualizan.

## Pendiente

- Avisos de facturas emitidas y no cobradas.

## Herramientas MCP

| Lectura | Para qué |
| --- | --- |
| `get_financial_overview` | Foto completa: patrimonio, efectivo, ahorro, colchón, invertible y alertas |
| `get_spending_analysis` | Un periodo: totales, categorías, 50/30/20, presupuestos, comercios |
| `get_spending_trends` | Meses × categorías |
| `get_spending_insights` | Previsión de fin de mes, cargos próximos, subidas, duplicados, picos |
| `list_spending_movements` | Detalle con comercio, persona, origen de la categoría y casaciones |
| `get_spending_review` | Lo pendiente de decidir |
| `get_spending_profile` | Categorías, criterios, notas de la casa y presupuestos |
| `get_tax_cost` | Coste fiscal estimado de fondos y acciones, por lotes FIFO ([detalle](coste-fiscal.md)) |
| `get_business_summary` | Facturas cobradas y gastos de la actividad, por trimestre |

| Escritura | Para qué |
| --- | --- |
| `categorize_spending_movements` | Clasificar, y recordarlo para el comercio |
| `match_spending_reimbursement` | Confirmar, corregir o rechazar una casación |
| `refresh_bank_data` | Traer lo último de todos los bancos, sin pedir códigos |
| `mark_business_movement` | Separar la actividad de lo personal |
| `split_spending_movement`, `exclude_spending_movement` | Ajustes finos |
| `set_movement_note` | Lo que el usuario dice que fue un movimiento |
| `set_spending_budget`, `set_spending_preferences` | Presupuestos, notas de la casa y de la cartera, colchón y saldo de la remunerada |

Las de escritura solo existen si se desactiva «Solo lectura» y se pueden limitar
a «Actividad y etiquetas». Los números de tarjeta completos nunca salen por MCP.

## Ajustes tras contrastarlo con datos reales

- **Traspasos propios.** Un pago con tarjeta nunca es un traspaso, aunque el banco lo empareje
  por importe y día. El nombre del usuario es el que más se repite en sus traspasos; otro
  nombre solo cuenta como suyo si es el mismo escrito de otra forma.
- **Inversión sin extracto.** Si el bróker no comparte los movimientos de la cuenta, un
  traspaso propio seguido de una compra de importe parecido en 7 días cuenta como inversión.
- **Periodos sin datos.** Las medias y las comparaciones empiezan en `complete_since`: el
  primer día con datos de todos los bancos con los que se gasta.
- **Dinero disponible.** `available_cash` = efectivo − reserva para impuestos − pagos previstos.
  `investable_cash` descuenta además el colchón. La reserva es el porcentaje que elija el
  usuario sobre las facturas cobradas en el trimestre pendiente de declarar.
- **Gastos fijos.** Se agrupan por persona o comercio y categoría. Un plan que cambió de precio
  vuelve a ser fijo cuando los dos últimos cargos coinciden.
- **Asistentes.** Clasifican solos únicamente si el usuario marca la casilla, no cambian lo
  que él decidió y pueden rechazar una pareja sin vetar el ingreso.
