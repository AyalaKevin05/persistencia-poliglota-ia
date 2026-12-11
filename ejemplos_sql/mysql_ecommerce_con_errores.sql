-- ============================================================================
-- SCRIPT DE PRUEBA 1: E-COMMERCE (DIALECTO MYSQL 8.0 CON ERRORES INTENCIONALES)
-- Comentario trampa para probar limpieza léxica: SERIAL TIMESTAMPTZ JSONB ::text
-- Contiene 4 tablas relacionadas (1:N y tabla puente N:M) con errores deliberados:
--   1. Error de sintaxis: falta coma tras `correo` en `clientes` y palabra mal escrita `PRIMARI KEY`.
--   2. Error de sintaxis: coma sobrante antes del cierre `)` en `productos`.
--   3. Error semántico de orden DDL: `pedidos` se intenta crear usando una FK con tipo
--      incompatible (`INT` con signo vs `INT UNSIGNED` de `clientes.id_cliente`).
-- ============================================================================

CREATE TABLE `clientes` (
    `id_cliente` INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `nombre_completo` VARCHAR(120) NOT NULL,
    `correo` VARCHAR(120) NOT NULL UNIQUE
    `ciudad` VARCHAR(80) NOT NULL DEFAULT 'Medellin',
    `fecha_registro` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARI KEY (`id_cliente`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `productos` (
    `id_producto` INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `sku` VARCHAR(40) NOT NULL UNIQUE,
    `nombre_producto` VARCHAR(140) NOT NULL,
    `categoria` ENUM('TECNOLOGIA', 'HOGAR', 'LIBROS', 'DEPORTES') NOT NULL DEFAULT 'TECNOLOGIA',
    `precio_actual` DECIMAL(12, 2) NOT NULL,
    `stock` INT UNSIGNED NOT NULL DEFAULT 10,
    PRIMARY KEY (`id_producto`),
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `pedidos` (
    `id_pedido` INT UNSIGNED NOT NULL AUTO_INCREMENT,
    -- Error semántico en MySQL 8: `id_cliente` carece de UNSIGNED, incompatible con `clientes.id_cliente`
    `id_cliente` INT NOT NULL,
    `estado_pedido` ENUM('PENDIENTE', 'PAGADO', 'ENVIADO', 'ENTREGADO') NOT NULL DEFAULT 'PENDIENTE',
    `fecha_pedido` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    `total_pedido` DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    PRIMARY KEY (`id_pedido`),
    CONSTRAINT `fk_pedidos_cliente` FOREIGN KEY (`id_cliente`) REFERENCES `clientes` (`id_cliente`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `detalle_pedido` (
    `id_pedido` INT UNSIGNED NOT NULL,
    `id_producto` INT UNSIGNED NOT NULL,
    `cantidad` INT UNSIGNED NOT NULL DEFAULT 1,
    `precio_unitario` DECIMAL(12, 2) NOT NULL,
    PRIMARY KEY (`id_pedido`, `id_producto`),
    CONSTRAINT `fk_detalle_pedido` FOREIGN KEY (`id_pedido`) REFERENCES `pedidos` (`id_pedido`),
    CONSTRAINT `fk_detalle_producto` FOREIGN KEY (`id_producto`) REFERENCES `productos` (`id_producto`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
