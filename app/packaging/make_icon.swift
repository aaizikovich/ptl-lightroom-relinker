// Draws the app icon: a folder with a chain link, on the Mac icon grid.
//   swift app/packaging/make_icon.swift app/Resources/AppIcon.icns
import AppKit

let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "AppIcon.icns"

func color(_ hex: UInt32, _ a: CGFloat = 1) -> CGColor {
    CGColor(red: CGFloat((hex >> 16) & 255) / 255, green: CGFloat((hex >> 8) & 255) / 255,
            blue: CGFloat(hex & 255) / 255, alpha: a)
}

func draw(_ px: Int) -> Data {
    let s = CGFloat(px) / 1024
    let ctx = CGContext(data: nil, width: px, height: px, bitsPerComponent: 8, bytesPerRow: 0,
                        space: CGColorSpace(name: CGColorSpace.sRGB)!,
                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    ctx.scaleBy(x: s, y: s)

    // Background: the 824-point square of the Mac icon grid, with a soft shadow.
    let bg = CGPath(roundedRect: CGRect(x: 100, y: 100, width: 824, height: 824), cornerWidth: 185, cornerHeight: 185, transform: nil)
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 28, color: color(0x000000, 0.35))
    ctx.addPath(bg); ctx.setFillColor(color(0x15233F)); ctx.fillPath()
    ctx.restoreGState()
    ctx.saveGState()
    ctx.addPath(bg); ctx.clip()
    let grad = CGGradient(colorsSpace: nil, colors: [color(0x22365F), color(0x0E1729)] as CFArray, locations: [0, 1])!
    ctx.drawLinearGradient(grad, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 100), options: [])
    ctx.restoreGState()

    // The folder.
    let folder = CGMutablePath()
    folder.addRoundedRect(in: CGRect(x: 214, y: 300, width: 596, height: 400), cornerWidth: 44, cornerHeight: 44)
    folder.addRoundedRect(in: CGRect(x: 214, y: 640, width: 250, height: 110), cornerWidth: 40, cornerHeight: 40)
    ctx.addPath(folder); ctx.setFillColor(color(0xB9C6DE)); ctx.fillPath()
    let front = CGPath(roundedRect: CGRect(x: 214, y: 300, width: 596, height: 345), cornerWidth: 44, cornerHeight: 44, transform: nil)
    ctx.addPath(front); ctx.setFillColor(color(0xE9EEF7)); ctx.fillPath()

    // The chain link: two rings that pass through each other.
    ctx.saveGState()
    ctx.translateBy(x: 512, y: 462)
    ctx.rotate(by: .pi / 4)
    let ring = { (x: CGFloat) -> CGPath in
        CGPath(roundedRect: CGRect(x: x - 105, y: -56, width: 210, height: 112), cornerWidth: 56, cornerHeight: 56, transform: nil)
    }
    let amber = color(0xF2A33A), paper = color(0xE9EEF7)
    func stroke(_ path: CGPath, _ c: CGColor, _ w: CGFloat) {
        ctx.addPath(path); ctx.setStrokeColor(c); ctx.setLineWidth(w); ctx.strokePath()
    }
    let a = ring(-72), b = ring(72)
    stroke(a, amber, 40)
    stroke(b, paper, 70); stroke(b, amber, 40)          // b passes over a at the bottom crossing
    ctx.clip(to: CGRect(x: -60, y: 0, width: 120, height: 120))
    stroke(a, paper, 70); stroke(a, amber, 40)          // and under a at the top one
    ctx.restoreGState()

    let rep = NSBitmapImageRep(cgImage: ctx.makeImage()!)
    return rep.representation(using: .png, properties: [:])!
}

let set = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("AppIcon-\(getpid()).iconset")
try? FileManager.default.removeItem(at: set)
try FileManager.default.createDirectory(at: set, withIntermediateDirectories: true)
for size in [16, 32, 128, 256, 512] {
    try draw(size).write(to: set.appendingPathComponent("icon_\(size)x\(size).png"))
    try draw(size * 2).write(to: set.appendingPathComponent("icon_\(size)x\(size)@2x.png"))
}
try draw(1024).write(to: URL(fileURLWithPath: out).deletingPathExtension().appendingPathExtension("png"))
let p = Process()
p.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
p.arguments = ["-c", "icns", set.path, "-o", out]
try p.run(); p.waitUntilExit()
try? FileManager.default.removeItem(at: set)
print("Made \(out)")
