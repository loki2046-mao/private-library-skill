import Foundation
import PDFKit
import Vision
import CoreGraphics

do {
let args = CommandLine.arguments
if args.count < 3 { fatalError("usage: pdf-ocr INPUT.pdf OUTPUT_DIR [PAGE_LIMIT]") }
let input = URL(fileURLWithPath: args[1])
let output = URL(fileURLWithPath: args[2], isDirectory: true)
try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
guard let pdf = PDFDocument(url: input), !pdf.isLocked else { fatalError("PDF cannot be opened or is locked") }
let limit = args.count > 3 ? min(Int(args[3]) ?? pdf.pageCount, pdf.pageCount) : pdf.pageCount
for index in 0..<limit {
    let target = output.appendingPathComponent(String(format: "%05d.json", index + 1))
    if FileManager.default.fileExists(atPath: target.path) {
        if !args.contains("--force") { continue }
        if let data = try? Data(contentsOf: target),
           let row = try? JSONSerialization.jsonObject(with: data) as? [String:Any],
           row["engine"] as? String == "Apple Vision OCR" { continue }
    }
    try autoreleasepool {
        guard let page = pdf.page(at: index) else { throw NSError(domain:"PDFPage",code:index) }
        var text = page.string ?? ""
        var engine = "PDFKit"
        var confidence: Float = 1
        if args.contains("--force") || text.filter({ !$0.isWhitespace }).count < 80 {
            engine = "Apple Vision OCR"
            let bounds = page.bounds(for: .mediaBox)
            let scale = min(3.0, 2400.0 / max(bounds.width, bounds.height))
            let width = max(1, Int(bounds.width * scale)), height = max(1, Int(bounds.height * scale))
            guard let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { throw NSError(domain:"Render",code:index) }
            ctx.setFillColor(CGColor(gray:1,alpha:1)); ctx.fill(CGRect(x:0,y:0,width:width,height:height))
            ctx.scaleBy(x:scale,y:scale);ctx.translateBy(x:-bounds.origin.x,y:-bounds.origin.y)
            page.draw(with:.mediaBox,to:ctx)
            guard let image=ctx.makeImage() else { throw NSError(domain:"Render",code:index) }
            let request=VNRecognizeTextRequest()
            request.recognitionLevel = .accurate
            request.recognitionLanguages=["zh-Hans","zh-Hant","en-US"]
            request.usesLanguageCorrection=false
            try VNImageRequestHandler(cgImage:image,options:[:]).perform([request])
            let observations=request.results ?? []
            let matches=observations.compactMap { $0.topCandidates(1).first }
            text=matches.map { $0.string }.joined(separator:"\n")
            confidence=matches.isEmpty ? 0 : matches.reduce(Float(0)) {$0+$1.confidence}/Float(matches.count)
        }
        let row:[String:Any] = ["page":index+1,"total_pages":pdf.pageCount,"text":text,"engine":engine,"mean_confidence":confidence]
        let data=try JSONSerialization.data(withJSONObject:row,options:[.sortedKeys])
        try data.write(to:target,options:.atomic)
        print("page \(index+1)/\(pdf.pageCount) chars=\(text.count) engine=\(engine)");fflush(stdout)
    }
}

} catch {
    fputs("OCR failed: \(error)\n", stderr)
    exit(1)
}
