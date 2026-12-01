// Renders an HTML file to a PNG of a fixed size with WebKit (no browser needed): the social preview.
//   swift tools/render-card.swift tools/social-preview.html docs/social-preview.png 1280 640
import AppKit
import WebKit

let args = CommandLine.arguments
guard args.count == 5, let w = Double(args[3]), let h = Double(args[4]) else {
    FileHandle.standardError.write("usage: render-card.swift IN.html OUT.png WIDTH HEIGHT\n".data(using: .utf8)!)
    exit(2)
}
let input = URL(fileURLWithPath: args[1]), output = URL(fileURLWithPath: args[2])

final class Renderer: NSObject, WKNavigationDelegate {
    let view: WKWebView
    let w: Double, h: Double, output: URL
    init(width: Double, height: Double, output: URL) {
        w = width; h = height; self.output = output
        view = WKWebView(frame: NSRect(x: 0, y: 0, width: width, height: height))
        super.init()
        view.navigationDelegate = self
        view.appearance = NSAppearance(named: .darkAqua)
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        // let fonts and the canvas settle, then take the picture at 1x (the card's own pixel size)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {
            let cfg = WKSnapshotConfiguration()
            cfg.snapshotWidth = NSNumber(value: self.w)
            let (w, h, output) = (self.w, self.h, self.output)
            webView.takeSnapshot(with: cfg) { image, error in
                guard let image = image, let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff) else {
                    FileHandle.standardError.write("snapshot failed: \(String(describing: error))\n".data(using: .utf8)!)
                    exit(1)
                }
                let sized = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(w), pixelsHigh: Int(h),
                                             bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                             colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
                NSGraphicsContext.saveGraphicsState()
                NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: sized)
                rep.draw(in: NSRect(x: 0, y: 0, width: w, height: h))
                NSGraphicsContext.restoreGraphicsState()
                try! sized.representation(using: .png, properties: [:])!.write(to: output)
                exit(0)
            }
        }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        FileHandle.standardError.write("load failed: \(error)\n".data(using: .utf8)!)
        exit(1)
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let renderer = Renderer(width: w, height: h, output: output)
renderer.view.loadFileURL(input, allowingReadAccessTo: input.deletingLastPathComponent())
DispatchQueue.main.asyncAfter(deadline: .now() + 30) {
    FileHandle.standardError.write("timed out\n".data(using: .utf8)!)
    exit(1)
}
app.run()
