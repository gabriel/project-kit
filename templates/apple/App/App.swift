import AppCore
import SwiftUI

@main
struct StarterApp: App {
    var body: some Scene {
        WindowGroup {
            CounterView()
        }
    }
}

struct CounterView: View {
    @State private var counter = Counter()

    var body: some View {
        VStack(spacing: 20) {
            Text("@NAME@")
                .font(.title.bold())
            Text(counter.value, format: .number)
                .font(.system(size: 64, weight: .medium, design: .rounded))
                .monospacedDigit()
                .contentTransition(.numericText())
                .accessibilityLabel("Count \(counter.value)")
            HStack {
                Button("Reset") { counter = Counter() }
                    .disabled(counter.value == 0)
                Button("Add one", systemImage: "plus") { counter.increment() }
                    .buttonStyle(.borderedProminent)
            }
        }
        .animation(.default, value: counter.value)
        .padding(40)
    }
}
