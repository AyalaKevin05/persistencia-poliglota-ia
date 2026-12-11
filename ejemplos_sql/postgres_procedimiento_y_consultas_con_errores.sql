-- ============================================================================
-- SCRIPT DE PRUEBA 3: PROCEDIMIENTO ALMACENADO ($$...$$) + CALL + SELECT JOIN
-- Basado en la dinámica de Agentes Parte III (PostgreSQL con errores deliberados):
--   1. Error de sintaxis: falta coma después de `estado` en `pedidos`.
--   2. Error de sintaxis en rutina: `CREAT OR REPLACE PROCEDURE` mal escrito.
--   3. Incluye 3 tablas relacionadas (PK/FK), procedimiento almacenado PL/pgSQL,
--      ejecución `CALL aprobar_pedido(1)` y consulta `SELECT ... JOIN` para
--      demostrar traducción y ejecución de consultas equivalentes en NoSQL.
-- ============================================================================

CREATE TABLE clientes (
    id SERIAL PRIMARY KEY,
    nombre VARCHAR(100) NOT NULL,
    ciudad VARCHAR(80) NOT NULL
);

CREATE TABLE productos (
    id SERIAL PRIMARY KEY,
    nombre_producto VARCHAR(120) NOT NULL,
    precio NUMERIC(10, 2) NOT NULL CHECK (precio > 0)
);

CREATE TABLE pedidos (
    id SERIAL PRIMARY KEY,
    cliente_id INT NOT NULL REFERENCES clientes(id),
    producto_id INT NOT NULL REFERENCES productos(id),
    total NUMERIC(10, 2) NOT NULL,
    estado VARCHAR(30) NOT NULL DEFAULT 'PENDIENTE'
    fecha_pedido TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREAT OR REPLACE PROCEDURE aprobar_pedido(p_id INT)
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE pedidos SET estado = 'APROBADO' WHERE id = p_id;
END;
$$;

CALL aprobar_pedido(1);

SELECT c.nombre, c.ciudad, pr.nombre_producto, p.total, p.estado
FROM clientes c
JOIN pedidos p ON c.id = p.cliente_id
JOIN productos pr ON pr.id = p.producto_id;
