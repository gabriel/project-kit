import AppCore
import Testing

@Test func increment() {
    var counter = Counter()
    #expect(counter.value == 0)
    counter.increment()
    #expect(counter.value == 1)
}
