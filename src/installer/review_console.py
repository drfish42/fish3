"""Read-only boot console. Production writing is deliberately unwired."""
from review import review
from source import source_disk
from topology import snapshot


def main():
    result = review(lambda: source_disk(snapshot()), snapshot, 64 * 1024 * 1024, print, input)
    print("INSTALL_REVIEW_CONFIRMED_NO_WRITE" if result else "INSTALL_REVIEW_CANCELLED_NO_WRITE")


if __name__ == "__main__":
    main()
