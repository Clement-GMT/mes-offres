import Foundation
import Observation

/// Lance le moteur Python embarqué et surveille son démarrage.
@MainActor @Observable
final class Serveur {
    enum Etat: Equatable {
        case demarrage
        case pret(URL)
        case erreur(String)
    }

    private struct Echec: LocalizedError {
        let errorDescription: String?
    }

    private(set) var etat = Etat.demarrage
    @ObservationIgnored private var processus: Process?
    @ObservationIgnored private var lien: Pipe?

    static var dossierDonnees: URL {
        if let test = ProcessInfo.processInfo.environment["MES_OFFRES_DONNEES"], !test.isEmpty {
            return URL(filePath: test, directoryHint: .isDirectory)
        }
        return .applicationSupportDirectory.appending(path: "Mes Offres", directoryHint: .isDirectory)
    }

    private static var journal: URL { dossierDonnees.appending(path: "journal.log") }

    func demarrer() {
        arreter()
        etat = .demarrage
        Task {
            do {
                etat = .pret(try await lancer())
            } catch {
                arreter()
                let trace = (try? String(contentsOf: Self.journal, encoding: .utf8)) ?? ""
                etat = .erreur(error.localizedDescription + "\n\n" + trace.suffix(3000))
            }
        }
    }

    func arreter() {
        processus?.terminationHandler = nil
        try? lien?.fileHandleForWriting.close()
        if processus?.isRunning == true { processus?.terminate() }
        processus = nil
        lien = nil
    }

    private func lancer() async throws -> URL {
        guard let ressources = Bundle.main.resourceURL else { throw Echec(errorDescription: "App incomplète.") }
        let moteur = ressources.appending(path: "moteur")
        let logiciel = ressources.appending(path: "logiciel")
        let fichiers = FileManager.default
        try fichiers.createDirectory(at: Self.dossierDonnees, withIntermediateDirectories: true,
                                     attributes: [.posixPermissions: 0o700])
        fichiers.createFile(atPath: Self.journal.path, contents: nil)
        let sortie = try FileHandle(forWritingTo: Self.journal)
        let port = try Self.portLibre()

        var environnement = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("PYTHON") }
        environnement["MES_OFFRES_DONNEES"] = Self.dossierDonnees.path
        environnement["PLAYWRIGHT_BROWSERS_PATH"] = moteur.appending(path: "navigateurs").path
        environnement["PYTHONDONTWRITEBYTECODE"] = "1"
        environnement["PYTHONNOUSERSITE"] = "1"
        environnement["PYTHONUTF8"] = "1"

        let lien = Pipe()
        let processus = Process()
        processus.executableURL = moteur.appending(path: "python/bin/python3.14")
        processus.arguments = [logiciel.appending(path: "lanceur.py").path, String(port)]
        processus.currentDirectoryURL = logiciel
        processus.environment = environnement
        processus.standardInput = lien
        processus.standardOutput = sortie
        processus.standardError = sortie
        processus.terminationHandler = { [weak self] fini in
            let numero = fini.processIdentifier
            Task { @MainActor in
                guard let self, self.processus?.processIdentifier == numero, case .pret = self.etat else { return }
                self.etat = .erreur("Le moteur s’est arrêté.")
            }
        }
        try processus.run()
        self.processus = processus
        self.lien = lien

        let adresse = URL(string: "http://127.0.0.1:\(port)")!
        var sante = URLRequest(url: adresse.appending(path: "_stcore/health"))
        sante.timeoutInterval = 1
        // Le tout premier lancement est plus long : macOS vérifie les fichiers de l'app.
        for _ in 0..<450 {
            guard processus.isRunning else { throw Echec(errorDescription: "Le moteur s’est arrêté.") }
            if let (_, reponse) = try? await URLSession.shared.data(for: sante),
               (reponse as? HTTPURLResponse)?.statusCode == 200 {
                return adresse
            }
            try await Task.sleep(for: .milliseconds(200))
        }
        throw Echec(errorDescription: "Le moteur met trop de temps à répondre.")
    }

    /// Demande au système un port inutilisé.
    private static func portLibre() throws -> UInt16 {
        let prise = socket(AF_INET, SOCK_STREAM, 0)
        guard prise >= 0 else { throw Echec(errorDescription: "Aucun port disponible.") }
        defer { close(prise) }
        var adresse = sockaddr_in()
        adresse.sin_family = sa_family_t(AF_INET)
        adresse.sin_addr.s_addr = inet_addr("127.0.0.1")
        var taille = socklen_t(MemoryLayout<sockaddr_in>.size)
        let resultat = withUnsafeMutablePointer(to: &adresse) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(prise, $0, taille) == 0 ? getsockname(prise, $0, &taille) : -1
            }
        }
        guard resultat == 0 else { throw Echec(errorDescription: "Aucun port disponible.") }
        return UInt16(bigEndian: adresse.sin_port)
    }
}
