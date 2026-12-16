"""Host-side visual motion gate for disposable VM screenshots."""
from collections import Counter


class Frame:
    def __init__(self, ppm):
        magic, geometry, maximum, data = ppm.split(b"\n", 3)
        self.width, self.height = map(int, geometry.split())
        if magic != b"P6" or maximum != b"255" or len(data) != self.width * self.height * 3:
            raise ValueError("Invalid RGB screendump")
        self.samples = [data[i:i + 3] for i in range(0, len(data) - 2, 291)]
        self.lit = sum(max(pixel) > 0 for pixel in self.samples) / len(self.samples)
        self.colors = len(set(self.samples))

        # Sample local contrast at fixed locations outside the central title.
        # Uniform brightening can change every pixel without moving a fish.
        # A reversal in local contrast requires the relative image structure
        # to change at that point. Ignore differences near quantization noise.
        self.contrast = []
        for row in range(1, 53):
            y = row * self.height // 54
            for col in range(1, 95):
                x = col * self.width // 96
                if 22 <= col <= 74 and 14 <= row <= 41:
                    continue
                i = 3 * (y * self.width + x)
                dx = 3 * max(1, self.width // 160)
                dy = 3 * self.width * max(1, self.height // 90)
                current = sum(data[i:i + 3])
                self.contrast.append((row // 9, col // 16,
                                      current - sum(data[i + dx:i + dx + 3]),
                                      current - sum(data[i + dy:i + dy + 3])))

    def movement(self, previous):
        if (self.width, self.height) != (previous.width, previous.height):
            return 0, 0
        changed = sum(a != b for a, b in zip(self.samples, previous.samples)) / len(self.samples)
        cells = Counter()
        for (row, col, x, y), (_, _, old_x, old_y) in zip(self.contrast, previous.contrast):
            if any(min(a, b) <= -6 and max(a, b) >= 6 for a, b in ((x, old_x), (y, old_y))):
                cells[row, col] += 1
        return changed, sum(count >= 4 for count in cells.values())

    def recognizable(self):
        return self.lit >= .65 and self.colors >= 500
