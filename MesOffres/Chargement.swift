import SwiftUI

/// Pile de cartes qui tourne pendant que le moteur démarre.
struct Chargement: View {
    @Environment(\.accessibilityReduceMotion) private var calme
    @State private var tour = 0
    private let couleurs: [Color] = [.orangeVif, .cyanDoux, .rosePale, .citron]

    var body: some View {
        VStack(spacing: 34) {
            ZStack {
                ForEach(couleurs.indices, id: \.self) { i in
                    let rang = (i + couleurs.count - tour % couleurs.count) % couleurs.count
                    RoundedRectangle(cornerRadius: 22, style: .continuous)
                        .fill(couleurs[i])
                        .frame(width: 220, height: 120)
                        .scaleEffect(1 - CGFloat(rang) * 0.08)
                        .offset(y: CGFloat(rang) * -20)
                        .zIndex(Double(-rang))
                }
            }
            .padding(.top, 60)
            .accessibilityHidden(true)
            Text("Mes Offres se prépare…")
                .font(.custom("Avenir Next", size: 20).weight(.medium))
                .foregroundStyle(Color.encre)
        }
        .task {
            guard !calme else { return }
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(850))
                withAnimation(.spring(duration: 0.55, bounce: 0.3)) { tour += 1 }
            }
        }
    }
}

struct Panne: View {
    let detail: String
    let relancer: () -> Void

    var body: some View {
        VStack(spacing: 14) {
            Text("Le logiciel n’a pas démarré")
                .font(.custom("Avenir Next", size: 26).weight(.semibold))
            ScrollView {
                Text(detail).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxWidth: 620, maxHeight: 180)
            Button("Réessayer", action: relancer)
                .buttonStyle(.borderedProminent)
                .tint(.orangeVif)
                .controlSize(.large)
        }
        .foregroundStyle(Color.encre)
        .padding(40)
        .background(.white, in: RoundedRectangle(cornerRadius: 34, style: .continuous))
        .padding(40)
    }
}
