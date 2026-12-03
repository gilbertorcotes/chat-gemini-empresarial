import os
import sqlite3

os.makedirs("datos_servidor", exist_ok=True)

# 1. Crear archivo de políticas en el disco del servidor
with open("datos_servidor/politicas.txt", "w", encoding="utf-8") as f:
    f.write(
        "POLÍTICAS COMERCIALES 2026:\n"
        "- Todo cliente con compras mayores a $40,000 MXN recibe 10% de descuento.\n"
        "- Los pagos vencidos a más de 30 días generan un recargo del 3%.\n"
        "- Contacto de soporte interno: soporte@empresa.mx\n"
    )

# 2. Crear Base de Datos SQLite con registros de prueba
conn = sqlite3.connect("datos_servidor/empresa.db")
cursor = conn.cursor()

cursor.execute("DROP TABLE IF EXISTS ventas")
cursor.execute("""
    CREATE TABLE ventas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cliente TEXT,
        rfc TEXT,
        producto TEXT,
        monto REAL,
        estatus TEXT
    )
""")

datos_prueba = [
    ("Carlos Mendoza", "MEMC850101ABC", "Licencia Enterprise", 55000.0, "Pagado"),
    ("Ana Sofía Ruiz", "RUSA900512XYZ", "Servidor Dedicado", 28000.0, "Vencido 45 días"),
    ("Roberto Gómez", "GORO781120H12", "Consultoría Cloud", 42000.0, "Pagado"),
]

cursor.executemany(
    "INSERT INTO ventas (cliente, rfc, producto, monto, estatus) VALUES (?, ?, ?, ?, ?)",
    datos_prueba,
)
conn.commit()
conn.close()

print("Datos de prueba creados exitosamente en 'datos_servidor/'.")
