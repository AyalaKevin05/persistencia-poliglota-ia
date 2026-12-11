-- ============================================================================
-- SCRIPT DE PRUEBA 4: SISTEMA HOSPITALARIO (MYSQL 8.0 + PROCEDIMIENTO DELIMITER)
-- Incluye 4 tablas relacionadas (PK/FK), procedimiento almacenado MySQL,
-- ejecución `CALL`, consulta `SELECT JOIN` y 3 errores intencionales:
--   1. Error léxico: `AUTO_INCREMEN` mal escrito en `especialidades`.
--   2. Error sintáctico: falta coma tras `telefono` en `pacientes`.
--   3. Error semántico: `citas_medicas` referencia `medicos(id_doctor_inexistente)`
--      en vez de `medicos(id_medico)`.
-- ============================================================================

CREATE TABLE `especialidades` (
    `id_especialidad` INT UNSIGNED NOT NULL AUTO_INCREMEN,
    `nombre_especialidad` VARCHAR(100) NOT NULL UNIQUE,
    `consultorio_piso` TINYINT UNSIGNED NOT NULL DEFAULT 2,
    PRIMARY KEY (`id_especialidad`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `medicos` (
    `id_medico` INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `registro_medico` VARCHAR(30) NOT NULL UNIQUE,
    `nombre_medico` VARCHAR(120) NOT NULL,
    `id_especialidad` INT UNSIGNED NOT NULL,
    PRIMARY KEY (`id_medico`),
    CONSTRAINT `fk_medico_esp` FOREIGN KEY (`id_especialidad`) REFERENCES `especialidades` (`id_especialidad`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `pacientes` (
    `id_paciente` INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `documento` VARCHAR(25) NOT NULL UNIQUE,
    `nombre_paciente` VARCHAR(120) NOT NULL,
    `telefono` VARCHAR(20) NOT NULL
    `eps` VARCHAR(80) NOT NULL DEFAULT 'SURA',
    PRIMARY KEY (`id_paciente`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `citas_medicas` (
    `id_cita` INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `id_paciente` INT UNSIGNED NOT NULL,
    `id_medico` INT UNSIGNED NOT NULL,
    `fecha_cita` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `costo_consulta` DECIMAL(10, 2) NOT NULL DEFAULT 85000.00,
    `estado_cita` ENUM('PROGRAMADA', 'ATENDIDA', 'CANCELADA') NOT NULL DEFAULT 'PROGRAMADA',
    PRIMARY KEY (`id_cita`),
    CONSTRAINT `fk_cita_paciente` FOREIGN KEY (`id_paciente`) REFERENCES `pacientes` (`id_paciente`),
    CONSTRAINT `fk_cita_medico` FOREIGN KEY (`id_medico`) REFERENCES `medicos` (`id_doctor_inexistente`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

DELIMITER //
CREATE PROCEDURE `sp_atender_cita`(IN p_id_cita INT UNSIGNED)
BEGIN
    UPDATE `citas_medicas`
    SET `estado_cita` = 'ATENDIDA'
    WHERE `id_cita` = p_id_cita;
END //
DELIMITER ;

CALL `sp_atender_cita`(1);

SELECT p.`nombre_paciente`, p.`eps`, m.`nombre_medico`, c.`costo_consulta`, c.`estado_cita`
FROM `citas_medicas` c
JOIN `pacientes` p ON p.`id_paciente` = c.`id_paciente`
JOIN `medicos` m ON m.`id_medico` = c.`id_medico`;
