from groq import Groq

# Usamos tu misma API Key
import os
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "TU_API_KEY_AQUI")

print("Conectando con Groq...")
modelos = client.models.list()

print("\n=== MODELOS DISPONIBLES PARA TU CUENTA ===")
for modelo in modelos.data:
    print(f"- {modelo.id}")
print("=========================================\n")