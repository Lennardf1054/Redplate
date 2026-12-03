"""A stable max-heap for approved priority orders.

Higher priority values are served first. When priorities tie, the order that
entered the heap first is served first (FIFO tie-breaking).
"""


class PriorityHeap:
    def __init__(self):
        self._items = []
        self._sequence = 0

    def is_empty(self):
        return len(self._items) == 0

    def size(self):
        return len(self._items)

    def _higher(self, left, right):
        # Higher priority wins; earlier insertion wins when priorities tie.
        return (left[0], -left[1]) > (right[0], -right[1])

    def enqueue(self, item, priority=2):
        """Insert an item with its priority; ties retain arrival order."""
        entry = (int(priority), self._sequence, item)
        self._sequence += 1
        self._items.append(entry)
        child = len(self._items) - 1

        # Sift upward until the max-heap property is restored.
        while child > 0:
            parent = (child - 1) // 2
            if not self._higher(self._items[child], self._items[parent]):
                break
            self._items[child], self._items[parent] = self._items[parent], self._items[child]
            child = parent

    def peek(self):
        if self.is_empty():
            raise IndexError("Cannot peek at an empty priority heap")
        return self._items[0][2]

    def dequeue(self):
        """Remove and return the highest-priority, earliest-arrived item."""
        if self.is_empty():
            raise IndexError("Cannot dequeue from an empty priority heap")

        highest = self._items[0][2]
        last = self._items.pop()
        if self._items:
            self._items[0] = last
            parent = 0
            size = len(self._items)

            # Sift downward to restore the max-heap property.
            while True:
                left = 2 * parent + 1
                right = left + 1
                best = parent

                if left < size and self._higher(self._items[left], self._items[best]):
                    best = left
                if right < size and self._higher(self._items[right], self._items[best]):
                    best = right
                if best == parent:
                    break

                self._items[parent], self._items[best] = self._items[best], self._items[parent]
                parent = best

        return highest


# Existing min-heap retained for other project features and its unit tests.
class MinHeap:
    def __init__(self):
        self._data = []          # the tree lives in a plain list

    def is_empty(self):
        return len(self._data) == 0

    def size(self):
        return len(self._data)

    def peek(self):
        if self.is_empty():
            raise IndexError("Cannot peek at an empty heap")
        return self._data[0]     # smallest item is always at index 0

    def push(self, item):
        self._data.append(item)                  # add at the end
        self._sift_up(len(self._data) - 1)       # then fix its position

    def pop(self):
        if self.is_empty():
            raise IndexError("Cannot pop from an empty heap")
        root = self._data[0]         # save the smallest item
        last = self._data.pop()      # remove the last item from the list
        if not self.is_empty():      # if anything is left...
            self._data[0] = last     # ...the last item takes the root's place
            self._sift_down(0)       # then sinks to where it belongs
        return root

    def _sift_up(self, i):
        while i > 0:
            parent = (i - 1) // 2
            if self._data[i] < self._data[parent]:
                self._data[i], self._data[parent] = self._data[parent], self._data[i]
                i = parent           # keep checking from the new spot
            else:
                break                # already in a good spot

    def _sift_down(self, i):
        n = len(self._data)
        while True:
            smallest = i
            left = 2 * i + 1
            right = 2 * i + 2
            if left < n and self._data[left] < self._data[smallest]:
                smallest = left
            if right < n and self._data[right] < self._data[smallest]:
                smallest = right
            if smallest == i:
                break                # no child is smaller, done
            self._data[i], self._data[smallest] = self._data[smallest], self._data[i]
            i = smallest             # keep sinking