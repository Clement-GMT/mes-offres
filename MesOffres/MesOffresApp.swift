import SwiftUI

@main
struct MesOffresApp: App {
    @NSApplicationDelegateAdaptor(Delegue.self) private var delegue

    var body: some Scene {
        Window("Mes Offres", id: "principale") {
            Contenu(serveur: delegue.serveur)
                .frame(minWidth: 760, minHeight: 560)
        }
        .windowStyle(.hiddenTitleBar)
        .defaultSize(width: 1360, height: 860)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("Ouvrir le dossier des données") {
                    NSWorkspace.shared.open(Serveur.dossierDonnees)
                }
            }
        }
    }
}

final class Delegue: NSObject, NSApplicationDelegate {
    @MainActor let serveur = Serveur()

    func applicationDidFinishLaunching(_ notification: Notification) {
        serveur.demarrer()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        serveur.arreter()
    }
}

struct Contenu: View {
    let serveur: Serveur

    var body: some View {
        ZStack {
            Color.lilas.ignoresSafeArea()
            switch serveur.etat {
            case .demarrage:
                Chargement()
            case .pret(let adresse):
                PageWeb(adresse: adresse).transition(.opacity)
            case .erreur(let detail):
                Panne(detail: detail) { serveur.demarrer() }
            }
        }
        .animation(.easeOut(duration: 0.35), value: serveur.etat)
    }
}

extension Color {
    static let lilas = Color(red: 0.859, green: 0.792, blue: 0.945)
    static let encre = Color(red: 0.137, green: 0.129, blue: 0.212)
    static let orangeVif = Color(red: 0.910, green: 0.384, blue: 0.165)
    static let cyanDoux = Color(red: 0.384, green: 0.796, blue: 0.851)
    static let rosePale = Color(red: 0.957, green: 0.639, blue: 0.631)
    static let citron = Color(red: 0.722, green: 0.933, blue: 0.337)
}
