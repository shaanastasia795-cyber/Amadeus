using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Collections.Generic;

// Rasterize the application's existing triangular lettermark for the Windows shell.
class IconBuild {
    public static void Main(string[] args) {
        int[] sizes = { 16, 20, 24, 32, 40, 48, 64, 128, 256 };
        using (BinaryWriter writer = new BinaryWriter(File.Create(args[0]))) {
            writer.Write((short)0); writer.Write((short)1); writer.Write((short)sizes.Length);
            var frames = new List<byte[]>();
            int offset = 6 + 16 * sizes.Length;
            foreach(int size in sizes) {
                using (var image = new Bitmap(size,size))
                using (Graphics g = Graphics.FromImage(image))
                using (var paper = new SolidBrush(Color.FromArgb(255,28,29,37)))
                using (var red = new LinearGradientBrush(new Rectangle(0,0,52,52),Color.FromArgb(255,255,137,133),Color.FromArgb(255,236,44,67),90))
                using (var plate = new GraphicsPath())
                using (var stream = new MemoryStream()) {
                    g.SmoothingMode = SmoothingMode.AntiAlias;
                    g.ScaleTransform(size/52f,size/52f);
                    plate.AddArc(1,1,22,22,180,90);
                    plate.AddArc(29,1,22,22,270,90);
                    plate.AddArc(29,29,22,22,0,90);
                    plate.AddArc(1,29,22,22,90,90);
                    plate.CloseFigure();
                    g.FillPath(paper,plate);
                    g.TranslateTransform(5,5);
                    g.FillPolygon(red,new[]{new Point(21,1),new Point(1,38),new Point(9,38),new Point(21,15),new Point(28,28),new Point(36,28)});
                    g.FillPolygon(red,new[]{new Point(14,38),new Point(18,31),new Point(37,31),new Point(41,38)});
                    g.FillPolygon(Brushes.MistyRose,new[]{new Point(21,20),new Point(17,28),new Point(25,28)});
                    image.Save(stream,ImageFormat.Png);
                    frames.Add(stream.ToArray());
                    writer.Write((byte)size);writer.Write((byte)size);writer.Write((short)0);writer.Write((short)1);writer.Write((short)32);
                    writer.Write((int)stream.Length);writer.Write(offset);offset+=(int)stream.Length;
                }
            }
            foreach(byte[] data in frames)writer.Write(data);
        }
    }
}
