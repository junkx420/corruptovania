using System.Security.Cryptography;
using System.Text;
using MP3Randomizer;
using Xunit;

namespace MP3Randomizer.Tests;

// T61 (SPEC E38): AP item pickups with a recolored model per Archipelago item classification.
public class ApItemModelsTests
{
    private static readonly ItemName[] TierItems = [ItemName.APItemProgression, ItemName.APItemUseful, ItemName.APItemFiller];

    private static string Permalink(string items)
    {
        string body = "00" + items;
        string sha = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(body)));
        return body + sha.Substring(0, 5).ToLowerInvariant();
    }

    private static ushort Endpoint(byte[] block, int which) => (ushort)((block[which * 2] << 8) | block[which * 2 + 1]);

    private static uint Indices(byte[] block) => (uint)((block[4] << 24) | (block[5] << 16) | (block[6] << 8) | block[7]);

    // Decoded RGBA of all 16 texels of one CMPR 4x4 block (GX rules).
    private static (int r, int g, int b, int a)[] Decode(byte[] block)
    {
        ushort c0 = Endpoint(block, 0), c1 = Endpoint(block, 1);
        (int, int, int) Rgb(ushort c)
        {
            (double r, double g, double b) = ApItemModels.from_565(c);
            return ((int)Math.Round(r * 255), (int)Math.Round(g * 255), (int)Math.Round(b * 255));
        }
        var (r0, g0, b0) = Rgb(c0);
        var (r1, g1, b1) = Rgb(c1);
        var palette = c0 > c1
            ? new[] { (r0, g0, b0, 255), (r1, g1, b1, 255), ((2 * r0 + r1) / 3, (2 * g0 + g1) / 3, (2 * b0 + b1) / 3, 255), ((r0 + 2 * r1) / 3, (g0 + 2 * g1) / 3, (b0 + 2 * b1) / 3, 255) }
            : new[] { (r0, g0, b0, 255), (r1, g1, b1, 255), ((r0 + r1) / 2, (g0 + g1) / 2, (b0 + b1) / 2, 255), (0, 0, 0, 0) };
        uint indices = Indices(block);
        return Enumerable.Range(0, 16).Select(i => palette[(indices >> (30 - 2 * i)) & 3]).ToArray();
    }

    private static byte[] Block(ushort c0, ushort c1, uint indices) =>
        [(byte)(c0 >> 8), (byte)c0, (byte)(c1 >> 8), (byte)c1, .. Conversion.u32_to_4b(indices)];

    [Fact]
    public void Decoder_MapsLettersEFGToTierItems()
    {
        Assert.Equal(TierItems.Prepend(ItemName.APItem), MP3Permalink.decode_permalink(Permalink("AEFG")));
    }

    [Theory]
    [InlineData(ItemName.APItemProgression, ApItemModels.Tier.Progression)]
    [InlineData(ItemName.APItemUseful, ApItemModels.Tier.Useful)]
    [InlineData(ItemName.APItemFiller, ApItemModels.Tier.Filler)]
    public void TierItem_IsApItemWithItsOwnModel(ItemName name, ApItemModels.Tier tier)
    {
        Item plain = Item.get_item_data(ItemName.APItem);
        Item item = Item.get_item_data(name);

        Assert.Equal(ApItemModels.model_id(tier), Conversion.b_to_u64(item.model));
        Assert.Equal(plain.item_type, item.item_type);
        Assert.Equal(plain.amount, item.amount);
        Assert.Equal(plain.capacity, item.capacity);
        Assert.Equal(plain.memo, item.memo);
        Assert.Equal(plain.scan, item.scan);
        Assert.Equal(plain.pickup_effect, item.pickup_effect);
        Assert.Equal(plain.streamed_audio, item.streamed_audio);
    }

    [Fact]
    public void PlainApItem_KeepsTheEnergyCellModel()
    {
        Assert.Equal(ApItemModels.SOURCE_MODEL_ID, Conversion.b_to_u64(Item.get_item_data(ItemName.APItem).model));
        Assert.Null(ApItemModels.tier_of(ItemName.APItem));
    }

    [Fact]
    public void SyntheticIds_AreDistinctAndFollowThePattern()
    {
        var ids = Enum.GetValues<ApItemModels.Tier>()
            .SelectMany(t => Enumerable.Range(0, 6).Select(i => ApItemModels.texture_id(t, i)).Append(ApItemModels.model_id(t)))
            .ToList();

        Assert.Equal(21, ids.Distinct().Count());
        Assert.All(ids, id => Assert.Equal(0xABCDABCDABCD0000ul, id & 0xFFFFFFFFFFFFFF00ul));
        Assert.DoesNotContain(Item.AP_ITEM_MEMO_ID, ids);
        Assert.Equal(0xABCDABCDABCD0010ul, ApItemModels.model_id(ApItemModels.Tier.Progression));
        Assert.Equal(0xABCDABCDABCD0036ul, ApItemModels.texture_id(ApItemModels.Tier.Filler, 5));
    }

    [Fact]
    public void Dependencies_TierModelLoadsItsSixTextures()
    {
        var table = MP3Dependencies.get_file_dependencies();
        foreach (ApItemModels.Tier tier in Enum.GetValues<ApItemModels.Tier>())
        {
            var dependencies = MP3Dependencies.get_dependencies_of(table, ApItemModels.model_id(tier), "CMDL");
            Assert.Equal(7, dependencies.Count);
            for (int i = 0; i < 6; i++)
            {
                Assert.Contains(dependencies, d => d.file_id == ApItemModels.texture_id(tier, i) && Encoding.ASCII.GetString(d.resource_type) == "TXTR");
            }
        }
        // The source model's table entry lists exactly the textures the copies replace.
        Assert.Equal(ApItemModels.SOURCE_TEXTURE_IDS.OrderBy(x => x), table[ApItemModels.SOURCE_MODEL_ID].Select(d => d.file_id).OrderBy(x => x));
    }

    [Fact]
    public void TierPickup_AddsTheRecoloredModelToTheArea()
    {
        PickupLocation[] locations = PickupLocations.get_pickup_locations();
        ItemName[] items = Enumerable.Repeat(ItemName.APItemUseful, locations.Length).ToArray();
        Patches patches = new Patches();
        PickupPatches.add_pickup_patches(patches, locations, items, false, false, MP3Dependencies.get_file_dependencies(), true);

        var all = patches.dependency_patches.Values.SelectMany(d => d).Select(d => d.file_id).ToHashSet();
        Assert.Contains(ApItemModels.model_id(ApItemModels.Tier.Useful), all);
        Assert.Contains(ApItemModels.texture_id(ApItemModels.Tier.Useful, 5), all);
        Assert.DoesNotContain(ApItemModels.SOURCE_MODEL_ID, all);
    }

    [Fact]
    public void BuildResources_WithoutTierItemsReadsNothing()
    {
        // The input path does not exist: any read would throw.
        var result = ApItemModels.build_resources("does-not-exist", ["Metroid1.pak"], [ItemName.APItem, ItemName.PlasmaBeam]);

        Assert.Empty(result);
    }

    [Fact]
    public void Filler_TurnsEndpointsGray()
    {
        var look = ApItemModels.palette(ApItemModels.Tier.Filler);
        foreach (ushort color in new ushort[] { 0xF800, 0x07E0, 0x001F, 0x3D7A, 0xFFFF })
        {
            (double r, double g, double b) = ApItemModels.from_565(ApItemModels.transform_565(color, look));
            Assert.InRange(Math.Max(r, Math.Max(g, b)) - Math.Min(r, Math.Min(g, b)), 0.0, 0.02);
        }
    }

    [Fact]
    public void Progression_KeepsColorsSaturated()
    {
        var look = ApItemModels.palette(ApItemModels.Tier.Progression);
        (double r, double g, double b) = ApItemModels.from_565(ApItemModels.transform_565(0x07F4, look)); // green-cyan core
        (double _, double _, double s) = ApItemModels.rgb_to_hls(r, g, b);
        Assert.True(s > 0.8, $"saturation {s}");
        Assert.True(r > g, "hue rotated away from green");
    }

    [Fact]
    public void Useful_IsLessSaturatedThanTheOriginal()
    {
        var look = ApItemModels.palette(ApItemModels.Tier.Useful);
        (double r0, double g0, double b0) = ApItemModels.from_565(0x07F4);
        (double r, double g, double b) = ApItemModels.from_565(ApItemModels.transform_565(0x07F4, look));
        Assert.True(ApItemModels.rgb_to_hls(r, g, b).s < 0.5 * ApItemModels.rgb_to_hls(r0, g0, b0).s);
        Assert.True(ApItemModels.rgb_to_hls(r, g, b).s > 0.0);
    }

    [Fact]
    public void Recolor_KeepsTheBlockModeOfEveryBlock()
    {
        var random = new Random(61);
        foreach (ApItemModels.Tier tier in Enum.GetValues<ApItemModels.Tier>())
        {
            var look = ApItemModels.palette(tier);
            for (int n = 0; n < 5000; n++)
            {
                byte[] block = new byte[8];
                random.NextBytes(block);
                bool four = Endpoint(block, 0) > Endpoint(block, 1);
                var transparentBefore = Decode(block).Select(t => t.a == 0).ToArray();

                ApItemModels.recolor_block(block, 0, look);

                bool collapsed = Endpoint(block, 0) == Endpoint(block, 1);
                if (four && collapsed)
                {
                    Assert.Equal(0u, Indices(block)); // one color, never index 3 (transparent)
                }
                else
                {
                    Assert.Equal(four, Endpoint(block, 0) > Endpoint(block, 1));
                }
                Assert.Equal(transparentBefore, Decode(block).Select(t => t.a == 0).ToArray());
            }
        }
    }

    [Fact]
    public void Recolor_SwappedEndpointsKeepEveryTexelOnItsColor()
    {
        // Gray endpoints whose order flips: c0 = pure red (darker luma), c1 = pure green (brighter luma).
        byte[] block = Block(0xF800, 0x07E0, 0x1B1B1B1Bu);
        var look = ApItemModels.palette(ApItemModels.Tier.Filler);
        ushort g0 = ApItemModels.transform_565(0xF800, look), g1 = ApItemModels.transform_565(0x07E0, look);
        Assert.True(g0 < g1); // precondition: the order flips

        ApItemModels.recolor_block(block, 0, look);

        Assert.Equal(g1, Endpoint(block, 0));
        Assert.Equal(g0, Endpoint(block, 1));
        // Index 0 (red) now has to point at the transformed red, i.e. endpoint 1.
        var texels = Decode(block);
        var expectedRed = Decode(Block(g0, g0, 0))[0];
        Assert.Equal((expectedRed.r, expectedRed.g, expectedRed.b), (texels[0].r, texels[0].g, texels[0].b));
    }

    [Fact]
    public void Recolor_CollapsedFourColorBlockStaysOpaqueAndUntinted()
    {
        // Two different endpoints (c0 > c1, 4-color mode) that become the same gray: pure blue and a darker gray.
        var look = ApItemModels.palette(ApItemModels.Tier.Filler);
        ushort c0 = 0x001F;
        ushort gray = ApItemModels.transform_565(c0, look);
        ushort c1 = Enumerable.Range(0, c0).Select(c => (ushort)c).First(c => ApItemModels.transform_565(c, look) == gray);
        byte[] block = Block(c0, c1, 0xFFFFFFFFu);

        ApItemModels.recolor_block(block, 0, look);

        Assert.Equal(gray, Endpoint(block, 0));
        Assert.Equal(gray, Endpoint(block, 1));
        Assert.All(Decode(block), t => Assert.Equal(255, t.a));
    }

    [Fact]
    public void RecolorTexture_RejectsOtherFormats()
    {
        byte[] rgb565 = [0, 0, 0, 7, 0, 8, 0, 8, 0, 0, 0, 1, .. new byte[128]];
        Assert.Throws<InvalidDataException>(() => ApItemModels.recolor_cmpr_texture(rgb565, ApItemModels.palette(ApItemModels.Tier.Filler)));
    }

    [Fact]
    public void ReplaceIds_ReplacesEveryOccurrenceAndRequiresEachId()
    {
        byte[] data = [1, 2, .. Conversion.u64_to_8b(0x1111222233334444ul), 9, .. Conversion.u64_to_8b(0x1111222233334444ul), .. Conversion.u64_to_8b(0x5555666677778888ul)];
        var map = new Dictionary<ulong, ulong> { [0x1111222233334444ul] = 0xAAul, [0x5555666677778888ul] = 0xBBul };

        byte[] result = ApItemModels.replace_ids(data, map);

        Assert.Equal([1, 2, .. Conversion.u64_to_8b(0xAAul), 9, .. Conversion.u64_to_8b(0xAAul), .. Conversion.u64_to_8b(0xBBul)], result);
        Assert.Throws<InvalidDataException>(() => ApItemModels.replace_ids(data, new Dictionary<ulong, ulong> { [0x42ul] = 1ul }));
    }

    [Fact]
    public void Cmpd_KeepsBlockLayoutFlagsAndPadding()
    {
        byte[] header = [0, 0, 0, 0xA, 0, 8, 0, 8, 0, 0, 0, 1];
        byte[] body = Enumerable.Range(0, 64).Select(i => (byte)i).ToArray();
        var blocks = new List<ApItemModels.CmpdBlock>
        {
            new() { flag = 0x00, compressed = false, data = header },
            new() { flag = 0xC0, compressed = true, data = body },
        };

        byte[] built = ApItemModels.build_cmpd(blocks, data => [0xEE, 0xEE]);

        Assert.Equal("CMPD", Encoding.ASCII.GetString(built, 0, 4));
        Assert.Equal(0, built.Length % 64);
        Assert.Equal(new byte[] { 0, 0, 0, 2, 0x00, 0, 0, 12, 0, 0, 0, 12, 0xC0, 0, 0, 2, 0, 0, 0, 64 }, built[4..24]);
        Assert.Equal(header, built[24..36]);
        Assert.Equal(new byte[] { 0xEE, 0xEE }, built[36..38]);
        Assert.All(built[38..], b => Assert.Equal(0xFF, b));
    }

    [Fact]
    public void Cmpd_ParsesRawBlocks()
    {
        byte[] header = [0, 0, 0, 0xA, 0, 8, 0, 8, 0, 0, 0, 1];
        var blocks = new List<ApItemModels.CmpdBlock> { new() { flag = 0x00, compressed = false, data = header } };

        var parsed = ApItemModels.parse_cmpd(ApItemModels.build_cmpd(blocks, _ => throw new InvalidOperationException()));

        Assert.Single(parsed);
        Assert.Equal(header, parsed[0].data);
        Assert.False(parsed[0].compressed);
    }

    [Fact]
    public void Cmpd_StoresABlockThatDoesNotShrinkRaw()
    {
        byte[] data = Enumerable.Range(0, 16).Select(i => (byte)i).ToArray();
        var blocks = new List<ApItemModels.CmpdBlock> { new() { flag = 0xA0, compressed = true, data = data } };

        byte[] built = ApItemModels.build_cmpd(blocks, _ => new byte[16]);

        Assert.Equal(new byte[] { 0, 0, 0, 1, 0x00, 0, 0, 16, 0, 0, 0, 16 }, built[4..16]);
        var parsed = ApItemModels.parse_cmpd(built);
        Assert.False(parsed.Single().compressed);
        Assert.Equal(data, parsed.Single().data);
    }
}
