import SwiftUI
import WebKit

struct PageWeb: NSViewRepresentable {
    let adresse: URL

    func makeCoordinator() -> Coordinateur { Coordinateur(adresse: adresse) }

    func makeNSView(context: Context) -> WKWebView {
        let vue = WKWebView()
        vue.navigationDelegate = context.coordinator
        vue.uiDelegate = context.coordinator
        vue.underPageBackgroundColor = NSColor(Color.lilas)
        vue.load(URLRequest(url: adresse))
        return vue
    }

    func updateNSView(_ vue: WKWebView, context: Context) {}

    final class Coordinateur: NSObject, WKNavigationDelegate, WKUIDelegate {
        let adresse: URL

        init(adresse: URL) { self.adresse = adresse }

        /// Les annonces s'ouvrent dans le navigateur habituel, jamais dans l'app.
        private func ouvrirDehors(_ url: URL?) {
            guard let url, ["http", "https"].contains(url.scheme?.lowercased()) else { return }
            NSWorkspace.shared.open(url)
        }

        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            ouvrirDehors(action.request.url)
            return nil
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
            let url = action.request.url
            if action.targetFrame?.isMainFrame == true, url?.host != adresse.host || url?.port != adresse.port {
                ouvrirDehors(url)
                decisionHandler(.cancel)
            } else {
                decisionHandler(.allow)
            }
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            webView.load(URLRequest(url: adresse))
        }
    }
}
