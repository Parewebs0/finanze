# Coste fiscal de fondos y acciones

`get_tax_cost` (MCP, categoría posiciones, solo lectura) estima el coste fiscal
de lo que tienes hoy. **Es una estimación: hay que contrastarla con los datos
fiscales de la gestora o del bróker.**

## Reglas

- **FIFO por ISIN**, sumando todas las entidades: lo primero comprado es lo
  primero vendido.
- **Traspaso entre fondos**: no es una venta. Los lotes pasan al fondo de destino
  con su fecha y su coste; solo cambia el número de participaciones.
- **Comisiones**: las de compra suman al coste, las de venta restan del importe.
- **Cambio de custodio** del mismo ISIN: no altera los lotes.

## Cómo se casa un traspaso

Ningún bróker guarda el vínculo entre la salida y la entrada: MyInvestor da dos
operaciones sueltas, `TRANSFER_OUT` y `TRANSFER_IN` (o `SWITCH_FROM` y
`SWITCH_TO` si cambia la clase del fondo). Se deduce por importe y fecha:

1. Mismo importe, hasta 14 días entre ambas, como en el histórico de ganancias.
2. Si no, importe parecido (2 %). Se usa, pero se avisa con `APPROXIMATE_SWITCH`.

Primero dentro de la misma entidad. Si caben varias parejas no se elige ninguna:
las participaciones quedan sin coste (`AMBIGUOUS_SWITCH`).

## Traspasos sin entrada

Las participaciones que han salido de un fondo y no han llegado a otro se dan
aparte, en `unsettled_switches`, con su coste y sus fechas de compra:

- `IN_TRANSIT`: salió hace 14 días o menos. Sigue siendo tu dinero, no es una venta.
- `DESTINATION_UNKNOWN`: es más antiguo. Fue a una entidad que no está en Finanze
  o falta la entrada.
- `AMBIGUOUS_DESTINATION`: encajan varias entradas, que ya están en las posiciones
  sin coste. No hay que sumarlas dos veces.

## Por qué no coincide con las posiciones

En un fondo que ha recibido un traspaso, `initial_investment` y
`average_buy_price` no son el coste fiscal, y pueden no coincidir ni entre sí. En
MyInvestor salen de campos distintos (`investmentAddedValue` e
`initialInvestmentCurrency`), y una entidad puede reiniciarlos al valor del día
del traspaso.

## Cuándo no hay coste

Si las operaciones conocidas no explican las participaciones que tienes,
`history_complete` es `false`, no se da coste ni ganancia y `issues` dice por qué.
El hueco se arrastra: si a un fondo le falta una compra o una venta, lo que salió
de él hacia otro tampoco tiene coste fiable (`INCOMPLETE_ORIGIN`).
Los traspasos desde otra entidad llegan sin coste si esa entidad no está en
Finanze. Los lotes con compra desconocida aparecen sin fecha ni coste.

## Varias operaciones el mismo día

- **Un fondo repartido en varios traspasos el mismo día**: manda la hora y, si no
  la hay, la de la orden. Si siguen empatados y el orden cambia el coste de cada
  destino, no se da (`SAME_DAY_ORDER`).
- **Compras del mismo día a distinto precio** de las que solo sale una parte: se
  reparte en proporción y se avisa (`SAME_DAY_PURCHASES`).

## Lo que no se puede detectar

Un traspaso que llega de una entidad que no está en Finanze, por el mismo importe
exacto que otro que ha salido en esos 14 días, se toma por su pareja.

## Fuera del cálculo

- Planes de pensiones: no tributan como ganancia patrimonial.
- La regla de los dos meses para compensar pérdidas.
- Canjes, derechos y ampliaciones: dejan las participaciones sin coste.
- El cambio a euros: los valores en otra divisa se dan en la suya (`NOT_IN_EUROS`).
