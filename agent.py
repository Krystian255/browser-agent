
import json
import re
import subprocess
import requests

MODEL = "qwen3.5:9b"
OLLAMA_URL = "http://localhost:11434/api/chat"


def read_browser(url=None):
    code = ""

    if url:
        code += f"new_tab({json.dumps(url)})\n"
        code += "wait_for_load()\n"

    code += """
import json

data = {
    "title": js("document.title"),
    "text": js("document.body.innerText.slice(0, 10000)")
}

print("BROWSER_AGENT_DATA:" + json.dumps(data, ensure_ascii=False))
"""

    result = subprocess.run(
        ["uv", "run", "browser-use"],
        input=code,
        capture_output=True,
        text=True,
        timeout=120
    )

    for line in result.stdout.splitlines():
        if line.startswith("BROWSER_AGENT_DATA:"):
            return json.loads(
                line[len("BROWSER_AGENT_DATA:"):]
            )

    raise RuntimeError(
        "Nie udało się odczytać strony.\n"
        + result.stdout[-2000:]
        + result.stderr[-2000:]
    )


def summarize(text):
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL,
            "stream": False,
            "think": False,
            "messages": [
                {
                    "role": "system",
                    "content": """Jesteś polskim asystentem analizującym strony internetowe.

BEZWZGLĘDNE ZASADY:
1. Korzystaj wyłącznie z informacji zawartych w przekazanym tekście.
2. Nie dodawaj wiedzy z własnej pamięci.
3. Nie dopowiadaj nazw produktów, firm, technologii ani dat.
4. Jeśli czegoś nie ma w tekście, napisz, że strona tego nie podaje.
5. Nie przedstawiaj przypuszczeń jako faktów.
6. Odpowiadaj po polsku.
7. Podsumowanie ma być konkretne i zwięzłe."""
                },
                {
                    "role": "user",
                    "content": (
                        "Podsumuj najważniejsze informacje z tej strony:\n\n"
                        + text
                    )
                }
            ]
        },
        timeout=180
    )

    response.raise_for_status()

    return response.json()["message"]["content"].strip()


def main():
    print("\n===================================")
    print("       LOKALNY AGENT AI")
    print("       Model:", MODEL)
    print("       Przeglądarka: Chrome")
    print("===================================")
    print("Wpisz 'koniec', aby zakończyć.\n")

    while True:
        task = input("TY > ").strip()

        if task.lower() in ["koniec", "exit", "quit"]:
            break

        if not task:
            continue

        url_match = re.search(
            r'https?://[^\s\])>"\']+',
            task,
            re.IGNORECASE
        )

        url = (
            url_match.group(0).rstrip(".,;:!?")
            if url_match else None
        )

        wants_summary = any(
            word in task.lower()
            for word in [
                "podsumuj",
                "streść",
                "stresc",
                "opisz",
                "co jest na stronie"
            ]
        )

        wants_title = "tytuł" in task.lower()

        if not url and not wants_summary and not wants_title:
            print(
                "AGENT > Podaj adres strony albo poproś "
                "o analizę aktualnej strony.\n"
            )
            continue

        try:
            print("\nAGENT > Odczytuję stronę...")

            data = read_browser(url)

            print("\nTYTUŁ:", data["title"])

            if wants_summary:
                print(
                    "\nAGENT > Analizuję treść lokalnym modelem..."
                )

                print("\n" + summarize(data["text"]) + "\n")

            elif wants_title:
                print()

            else:
                print("\nPOCZĄTEK TREŚCI:")
                print(data["text"][:1500] + "\n")

        except Exception as error:
            print("\nBŁĄD:", str(error), "\n")


if __name__ == "__main__":
    main()

