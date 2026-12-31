# AI Generated File
## Unlike other files this file is AI generated
import threading

def test_concurrent_alias_creation(service, num_threads=100):
    results = []

    def try_create(thread_id):
        try:
            service.create("https://example.com/" + str(thread_id), thread_id, custom_alias="race-alias")
            results.append(("success", thread_id))
        except Exception as e:
            results.append(("failed", thread_id, str(e)))

    threads = []
    for i in range(num_threads):
        t = threading.Thread(target=try_create, args=(i,))
        threads.append(t)

    for t in threads:
        t.start()

    for t in threads:
        t.join()

    successes = [r for r in results if r[0] == "success"]
    failures = [r for r in results if r[0] == "failed"]

    print(f"Successes: {len(successes)}")
    print(f"Failures: {len(failures)}")

    for r in results:
        print(r)


if __name__ == "__main__":
    from repository import InMemoryLinkRepository
    from service import URLMappingService
    from generator import ShortCodeGeneratorBase62

    service = URLMappingService(InMemoryLinkRepository(), ShortCodeGeneratorBase62())
    test_concurrent_alias_creation(service)