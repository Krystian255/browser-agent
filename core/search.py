from ddgs import DDGS


def web_search(query):
    query = str(query).strip()

    if not query:
        raise ValueError("Podaj frazę do wyszukania.")

    if len(query) > 500:
        raise ValueError("Fraza wyszukiwania jest zbyt długa.")

    results = DDGS().text(
        query,
        max_results=6
    )

    output = []

    for item in results:
        output.append({
            "title": item.get("title", ""),
            "url": item.get("href", ""),
            "description": item.get("body", "")
        })

    return {
        "query": query,
        "count": len(output),
        "results": output
    }
