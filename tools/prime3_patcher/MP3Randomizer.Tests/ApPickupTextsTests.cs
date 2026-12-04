using System.Text;
using MP3Randomizer;
using Xunit;

namespace MP3Randomizer.Tests;

// T65: per-pickup texts for Archipelago items (docs/AP_PICKUP_TEXTS_T65.md).
public class ApPickupTextsTests
{
    private static readonly byte[] MemoStrgProperty = [145, 130, 37, 12];
    private static readonly string[] VanillaLanguageOrder = ["ENGL", "JAPN", "GERM", "FREN", "SPAN", "ITAL"];

    private static string Json(string pickups, string format = ApPickupTexts.FORMAT_NAME, int version = ApPickupTexts.FORMAT_VERSION) =>
        $"{{\"format\": \"{format}\", \"version\": {version}, \"pickups\": {pickups}}}";

    private static string AllLanguages(string text) =>
        "{" + string.Join(", ", VanillaLanguageOrder.Select(cc => $"\"{cc}\": \"{text}\"")) + "}";

    [Fact]
    public void MemoIds_UseTheirOwnRangeOfTheSyntheticPattern()
    {
        Assert.Equal(0xABCDABCDABCD0101uL, ApPickupTexts.memo_id(1));
        Assert.Equal(0xABCDABCDABCD0163uL, ApPickupTexts.memo_id(99));
        Assert.Throws<ArgumentOutOfRangeException>(() => ApPickupTexts.memo_id(0));
        Assert.Throws<ArgumentOutOfRangeException>(() => ApPickupTexts.memo_id(100));

        Dictionary<ulong, Dependency[]> taken = MP3Dependencies.get_file_dependencies();
        for (int index = 1; index <= 99; index++)
        {
            Assert.False(taken.ContainsKey(ApPickupTexts.memo_id(index)), $"pickup {index} ID collides with an existing resource");
        }
    }

    [Fact]
    public void Parse_ReadsTextsPerPickupAndLanguage()
    {
        var texts = ApPickupTexts.parse(Json("{\"5\": {\"ENGL\": \"Map Bombs for Finder\", \"GERM\": \"Map Bombs für Finder\"}, \"99\": {\"ENGL\": \"Hookshot for Link\"}}"));

        Assert.Equal([5, 99], texts.Keys.Order());
        Assert.Equal("Map Bombs for Finder", texts[5][Language.English]);
        Assert.Equal("Map Bombs für Finder", texts[5][Language.German]);
        Assert.Equal("Hookshot for Link", texts[99][Language.English]);
    }

    [Theory]
    [InlineData("{}", "other-format", 1, "format")]
    [InlineData("{}", ApPickupTexts.FORMAT_NAME, 2, "version")]
    [InlineData("{\"0\": {\"ENGL\": \"x\"}}", ApPickupTexts.FORMAT_NAME, 1, "index 1-99")]
    [InlineData("{\"100\": {\"ENGL\": \"x\"}}", ApPickupTexts.FORMAT_NAME, 1, "index 1-99")]
    [InlineData("{\"07\": {\"ENGL\": \"x\"}}", ApPickupTexts.FORMAT_NAME, 1, "index 1-99")]
    [InlineData("{\"7\": {\"DUTC\": \"x\", \"ENGL\": \"x\"}}", ApPickupTexts.FORMAT_NAME, 1, "unknown language")]
    [InlineData("{\"7\": {\"GERM\": \"x\"}}", ApPickupTexts.FORMAT_NAME, 1, "ENGL text is required")]
    [InlineData("{\"7\": {\"ENGL\": \"\"}}", ApPickupTexts.FORMAT_NAME, 1, "empty")]
    [InlineData("{\"7\": {\"ENGL\": \"a\\nb\"}}", ApPickupTexts.FORMAT_NAME, 1, "U+000A")]
    [InlineData("{\"7\": {\"ENGL\": 5}}", ApPickupTexts.FORMAT_NAME, 1, "must be a string")]
    [InlineData("{\"7\": \"x\"}", ApPickupTexts.FORMAT_NAME, 1, "must be an object")]
    [InlineData("[]", ApPickupTexts.FORMAT_NAME, 1, "\"pickups\" object")]
    public void Parse_RejectsBrokenInputWithAClearMessage(string pickups, string format, int version, string message)
    {
        InvalidDataException error = Assert.Throws<InvalidDataException>(() => ApPickupTexts.parse(Json(pickups, format, version)));
        Assert.Contains(message, error.Message);
    }

    [Fact]
    public void Parse_RejectsTooLongTextsAndNoJson()
    {
        string tooLong = new string('x', ApPickupTexts.MAX_TEXT_BYTES + 1);
        Assert.Throws<InvalidDataException>(() => ApPickupTexts.parse(Json($"{{\"1\": {{\"ENGL\": \"{tooLong}\"}}}}")));
        Assert.Throws<InvalidDataException>(() => ApPickupTexts.parse("not json"));
        // the limit counts UTF-8 bytes: 128 x "ü" = 256 bytes
        string umlauts = new string('ü', 128);
        Assert.Throws<InvalidDataException>(() => ApPickupTexts.parse(Json($"{{\"1\": {{\"ENGL\": \"{umlauts}\"}}}}")));
    }

    [Fact]
    public void Load_RejectsInvalidUtf8()
    {
        string path = Path.Combine(Path.GetTempPath(), $"t65_{Guid.NewGuid():N}.json");
        try
        {
            byte[] head = Encoding.UTF8.GetBytes($"{{\"format\": \"{ApPickupTexts.FORMAT_NAME}\", \"version\": 1, \"pickups\": {{\"1\": {{\"ENGL\": \"a");
            byte[] tail = Encoding.UTF8.GetBytes("\"}}}");
            File.WriteAllBytes(path, [.. head, 0xFF, .. tail]);
            InvalidDataException error = Assert.Throws<InvalidDataException>(() => ApPickupTexts.load(path));
            Assert.Contains("UTF-8", error.Message);
        }
        finally
        {
            File.Delete(path);
        }
    }

    // Minimal reader for the STRG layout STRG.export writes (version 3, no name table).
    private static (string[] languages, Dictionary<string, string[]> strings) ReadStrg(byte[] data)
    {
        static uint U32(byte[] d, int o) => (uint)(d[o] << 24 | d[o + 1] << 16 | d[o + 2] << 8 | d[o + 3]);
        Assert.Equal(0x87654321u, U32(data, 0));
        Assert.Equal(3u, U32(data, 4));
        int languageCount = (int)U32(data, 8);
        int stringCount = (int)U32(data, 12);
        Assert.Equal(0u, U32(data, 16)); // no name table
        Assert.Equal(0u, U32(data, 20));
        int pos = 24;
        string[] languages = new string[languageCount];
        for (int i = 0; i < languageCount; i++, pos += 4)
        {
            languages[i] = Encoding.ASCII.GetString(data, pos, 4);
        }
        int[][] offsets = new int[languageCount][];
        for (int i = 0; i < languageCount; i++)
        {
            pos += 4; // total size of this language's strings
            offsets[i] = new int[stringCount];
            for (int s = 0; s < stringCount; s++, pos += 4)
            {
                offsets[i][s] = (int)U32(data, pos);
            }
        }
        int blob = pos;
        Dictionary<string, string[]> strings = new();
        for (int i = 0; i < languageCount; i++)
        {
            strings[languages[i]] = offsets[i].Select(o =>
            {
                int length = (int)U32(data, blob + o);
                Assert.Equal(0, data[blob + o + 4 + length - 1]); // null-terminated
                return new UTF8Encoding(false, true).GetString(data, blob + o + 4, length - 1);
            }).ToArray();
        }
        return (languages, strings);
    }

    [Fact]
    public void BuildResources_WritesOneUncompressedStrgPerPickupInVanillaLanguageOrder()
    {
        string json = Json($"{{\"12\": {AllLanguages("Map Bombs für Finder")}, \"3\": {{\"ENGL\": \"Hookshot for Link\"}}}}");
        Dictionary<ulong, Resource> resources = ApPickupTexts.build_resources(ApPickupTexts.parse(json));

        Assert.Equal([ApPickupTexts.memo_id(3), ApPickupTexts.memo_id(12)], resources.Keys.Order());
        Resource strg = resources[ApPickupTexts.memo_id(12)];
        Assert.Equal("STRG", Encoding.ASCII.GetString(strg.resource_type));
        Assert.Equal(0u, strg.compression_flag);
        Assert.Equal(0, strg.modified_data.Length % 64);

        (string[] languages, Dictionary<string, string[]> strings) = ReadStrg(strg.modified_data);
        Assert.Equal(VanillaLanguageOrder, languages);
        Assert.All(languages, cc => Assert.Equal(["Map Bombs für Finder"], strings[cc]));

        (string[] onlyEnglish, Dictionary<string, string[]> english) = ReadStrg(resources[ApPickupTexts.memo_id(3)].modified_data);
        Assert.Equal(["ENGL"], onlyEnglish);
        Assert.Equal(["Hookshot for Link"], english["ENGL"]);
    }

    [Fact]
    public void CheckItems_AcceptsOnlyArchipelagoPlaceholders()
    {
        ItemName[] items = Enumerable.Repeat(ItemName.MissileExpansion, 100).ToArray();
        items[1] = ItemName.APItem;
        items[2] = ItemName.APItemProgression;
        items[3] = ItemName.APItemUseful;
        items[4] = ItemName.APItemFiller;
        var ok = ApPickupTexts.parse(Json("{\"1\": {\"ENGL\": \"a\"}, \"2\": {\"ENGL\": \"b\"}, \"3\": {\"ENGL\": \"c\"}, \"4\": {\"ENGL\": \"d\"}}"));
        ApPickupTexts.check_items(ok, items);

        var own = ApPickupTexts.parse(Json("{\"5\": {\"ENGL\": \"e\"}}"));
        InvalidDataException error = Assert.Throws<InvalidDataException>(() => ApPickupTexts.check_items(own, items));
        Assert.Contains("pickup 5", error.Message);
        Assert.Contains("MissileExpansion", error.Message);
    }

    private static byte[] MemoValue(Patches patches, PickupLocation location)
    {
        ScriptObjectModificationPatch memo = patches.object_modification_patches.Single(p =>
            p.script_types.SequenceEqual(["MEMO"]) && p.mrea_ids.SequenceEqual([location.mrea_id])
            && p.object_ids.SequenceEqual([(uint)Conversion.b_to_u16(location.memo_id)])
            && p.property_modifications.Any(m => m.property_id.SequenceEqual(MemoStrgProperty)));
        return memo.property_modifications.Single(m => m.property_id.SequenceEqual(MemoStrgProperty)).get_property_value([], 0);
    }

    [Fact]
    public void PickupPatches_GiveListedPickupsTheirOwnTextAndKeepTheRest()
    {
        PickupLocation[] locations = PickupLocations.get_pickup_locations();
        ItemName[] items = Enumerable.Repeat(ItemName.APItem, locations.Length).ToArray();
        items[7] = ItemName.MissileExpansion;
        Dictionary<int, ulong> overrides = new() { [5] = ApPickupTexts.memo_id(5), [9] = ApPickupTexts.memo_id(9) };
        Dictionary<ulong, Dependency[]> dependencies = MP3Dependencies.get_file_dependencies();
        Patches patches = new Patches();

        PickupPatches.add_pickup_patches(patches, locations, items, false, false, dependencies, true, overrides);

        Assert.Equal(Conversion.u64_to_8b(ApPickupTexts.memo_id(5)), MemoValue(patches, locations[5]));
        Assert.Equal(Conversion.u64_to_8b(ApPickupTexts.memo_id(9)), MemoValue(patches, locations[9])); // SpecialFunction location
        Assert.Equal(Conversion.u64_to_8b(Item.AP_ITEM_MEMO_ID), MemoValue(patches, locations[6]));
        Assert.Equal(Item.get_item_data(ItemName.MissileExpansion).memo, MemoValue(patches, locations[7]));
        foreach (int index in overrides.Keys)
        {
            Assert.Contains(patches.dependency_patches[locations[index].mrea_id],
                d => d.file_id == ApPickupTexts.memo_id(index) && Encoding.ASCII.GetString(d.resource_type) == "STRG");
        }
    }

    [Fact]
    public void PickupPatches_WithoutOverridesMatchTheOldCall()
    {
        PickupLocation[] locations = PickupLocations.get_pickup_locations();
        ItemName[] items = Enumerable.Repeat(ItemName.APItem, locations.Length).ToArray();
        Patches before = new Patches();
        Patches after = new Patches();
        PickupPatches.add_pickup_patches(before, locations, items, false, false, MP3Dependencies.get_file_dependencies(), true);
        PickupPatches.add_pickup_patches(after, locations, items, false, false, MP3Dependencies.get_file_dependencies(), true, new Dictionary<int, ulong>());

        Assert.Equal(before.object_modification_patches.Count, after.object_modification_patches.Count);
        for (int i = 1; i < locations.Length; i++)
        {
            Assert.Equal(MemoValue(before, locations[i]), MemoValue(after, locations[i]));
        }
    }

    [Fact]
    public void Configuration_ReadsThePickupTextsFlag()
    {
        string[] baseArgs = ["--input-path", "in", "--output-path", "out", "--layout", "SEED"];
        Assert.Null(Configuration.get_configuration(baseArgs).pickup_texts_path);
        Assert.Equal("texts.json", Configuration.get_configuration([.. baseArgs, "--pickup-texts", "texts.json"]).pickup_texts_path);
        Assert.Throws<ArgumentException>(() => Configuration.get_configuration([.. baseArgs, "--pickup-texts"]));
    }
}
