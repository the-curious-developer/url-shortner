from repository import InMemoryLinkRepository
from service import URLMappingService
from generator import ShortCodeGeneratorBase62
from exceptions import URLShortenerError

def main():
    service = URLMappingService(InMemoryLinkRepository(), ShortCodeGeneratorBase62())

    try:
        # 1. Create a link with a generated code
        code1 = service.create("https://google.com", 1)
        print("Created generated code:", code1)

        # 2. Resolve it (click count should bump)
        long_url = service.get(code1)
        print("Resolved to:", long_url)

        # 3. Create a link with a custom alias
        code2 = service.create("https://chess.com", 1, custom_alias="my-chess")
        print("Created with alias:", code2)

        long_url2 = service.get(code2)
        print("Resolved alias to:", long_url2)

        # 4. Try creating with the same alias again -> should raise
        try:
            service.create("https://lichess.org", 2, custom_alias="my-chess")
        except URLShortenerError as e:
            print("Expected error (duplicate alias):", e)

        # 5. Get click count as the owner -> should work
        count = service.get_click_count_by_owner(code1, 1)
        print("Click count for code1 (owner):", count)

        # 6. Get click count as a different owner -> should raise
        try:
            service.get_click_count_by_owner(code1, 999)
        except URLShortenerError as e:
            print("Expected error (not owner):", e)

        # 7. Delete the link, then try resolving again -> should raise
        service.delete(code1, 1)
        print("Deleted code1")

        try:
            service.get(code1)
        except URLShortenerError as e:
            print("Expected error (resolve after delete):", e)

    except URLShortenerError as e:
        print("Error:", e)


if __name__ == "__main__":
    main()