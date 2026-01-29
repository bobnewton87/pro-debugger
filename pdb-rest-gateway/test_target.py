"""Simple test target for debugging."""

def calculate(x, y):
    result = x + y
    return result

def main():
    a = 10
    b = 20
    c = calculate(a, b)
    print(f"Result: {c}")
    return c

if __name__ == "__main__":
    main()
