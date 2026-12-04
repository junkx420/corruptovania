using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;

namespace MP3Randomizer;

// T61 (SPEC E38, docs/AP_ITEM_MODELS_T61.md): recolored copies of the Energy Cell model that ItemName.APItem shows,
// one per Archipelago item classification. The copies are built at patch time from the player's own PAKs: the CMDL
// gets new texture IDs, every texture is a CMPR texture whose block endpoints are recolored. No game data is stored.
public static class ApItemModels
{
	public enum Tier
	{
		Progression,
		Useful,
		Filler
	}

	// Source: static Energy Cell model (Item.get_item_data(ItemName.APItem).model) and its six CMPR textures.
	public const ulong SOURCE_MODEL_ID = 0x31EF1551AF0D30D8uL;

	public static readonly ulong[] SOURCE_TEXTURE_IDS = new ulong[6]
	{
		0xAA72058893E686E2uL,
		0xD9BE8060B5FDFAE0uL,
		0xACBF9F2195EBB5D9uL,
		0x991307FFA4811E21uL,
		0x4709E9D302957E83uL,
		0x7F18322A10237B2FuL
	};

	// Synthetic IDs (pattern 0xABCDABCDABCD00xx as Item.AP_ITEM_MEMO_ID): model 0x..T0, textures 0x..T1-0x..T6.
	private const ulong ID_BASE = 0xABCDABCDABCD0000uL;

	private const uint CMPR_FORMAT = 0xA;

	public static ulong model_id(Tier tier)
	{
		return ID_BASE + tier_nibble(tier) * 16;
	}

	public static ulong texture_id(Tier tier, int index)
	{
		if (index < 0 || index >= SOURCE_TEXTURE_IDS.Length)
		{
			throw new ArgumentOutOfRangeException(nameof(index));
		}
		return model_id(tier) + 1 + (ulong)index;
	}

	private static ulong tier_nibble(Tier tier)
	{
		return tier switch
		{
			Tier.Progression => 1uL,
			Tier.Useful => 2uL,
			Tier.Filler => 3uL,
			_ => throw new ArgumentOutOfRangeException(nameof(tier))
		};
	}

	public static Tier? tier_of(ItemName name)
	{
		return name switch
		{
			ItemName.APItemProgression => Tier.Progression,
			ItemName.APItemUseful => Tier.Useful,
			ItemName.APItemFiller => Tier.Filler,
			_ => null
		};
	}

	// Look of each tier: hue rotation in degrees, saturation factor (0 = gray from luma), value factor.
	public readonly struct Palette
	{
		public readonly double hue_degrees;

		public readonly double saturation;

		public readonly double value;

		public Palette(double hue_degrees, double saturation, double value)
		{
			this.hue_degrees = hue_degrees;
			this.saturation = saturation;
			this.value = value;
		}
	}

	public static Palette palette(Tier tier)
	{
		return tier switch
		{
			Tier.Progression => new Palette(130.0, 1.4, 1.0),
			Tier.Useful => new Palette(0.0, 0.25, 0.95),
			Tier.Filler => new Palette(0.0, 0.0, 0.9),
			_ => throw new ArgumentOutOfRangeException(nameof(tier))
		};
	}

	// Dependency entries for MP3Dependencies: each model copy depends on its six texture copies.
	public static void add_file_dependencies(Dictionary<ulong, Dependency[]> dictionary)
	{
		foreach (Tier tier in Enum.GetValues(typeof(Tier)))
		{
			Dependency[] textures = new Dependency[SOURCE_TEXTURE_IDS.Length];
			for (int i = 0; i < SOURCE_TEXTURE_IDS.Length; i++)
			{
				textures[i] = Dependency.import(texture_id(tier, i), "TXTR");
				dictionary[texture_id(tier, i)] = new Dependency[0];
			}
			dictionary[model_id(tier)] = textures;
		}
	}

	// Builds the resources of every tier that occurs in the item list. Nothing is read or built without tier items,
	// so layouts without them produce the same PAKs as before T61.
	public static Dictionary<ulong, Resource> build_resources(string input_path, string[] pak_filenames, IEnumerable<ItemName> items)
	{
		Dictionary<ulong, Resource> result = new Dictionary<ulong, Resource>();
		List<Tier> tiers = items.Select(tier_of).Where(t => t.HasValue).Select(t => t.Value).Distinct().ToList();
		if (tiers.Count == 0)
		{
			return result;
		}
		List<ulong> wanted = new List<ulong> { SOURCE_MODEL_ID };
		wanted.AddRange(SOURCE_TEXTURE_IDS);
		Dictionary<ulong, byte[]> sources = read_raw_resources(input_path, pak_filenames, wanted);
		foreach (Tier tier in tiers)
		{
			Palette look = palette(tier);
			Dictionary<ulong, ulong> id_map = new Dictionary<ulong, ulong>();
			for (int i = 0; i < SOURCE_TEXTURE_IDS.Length; i++)
			{
				ulong new_id = texture_id(tier, i);
				id_map[SOURCE_TEXTURE_IDS[i]] = new_id;
				byte[] texture = transform_compressed(sources[SOURCE_TEXTURE_IDS[i]], data => recolor_cmpr_texture(data, look));
				result[new_id] = Resource.to_resource(new_id, "TXTR", 1u, texture);
			}
			byte[] model = transform_compressed(sources[SOURCE_MODEL_ID], data => replace_ids(data, id_map));
			result[model_id(tier)] = Resource.to_resource(model_id(tier), "CMDL", 1u, model);
		}
		return result;
	}

	// Raw (possibly CMPD-compressed) data of the given resources, from the first PAK that holds each one.
	private static Dictionary<ulong, byte[]> read_raw_resources(string input_path, string[] pak_filenames, List<ulong> ids)
	{
		Dictionary<ulong, byte[]> found = new Dictionary<ulong, byte[]>();
		foreach (string pak_filename in pak_filenames)
		{
			if (found.Count == ids.Count)
			{
				break;
			}
			using FileStream stream = File.Open(Path.Combine(input_path, pak_filename), FileMode.Open, FileAccess.Read);
			BinaryFileReader reader = new BinaryFileReader(stream);
			PakHeader.import(reader);
			TableOfContents.import(reader);
			NamedResourceTable.import(reader);
			ResourceTable resource_table = ResourceTable.import(reader);
			uint data_start = reader.current_index;
			foreach (ulong id in ids)
			{
				if (found.ContainsKey(id) || !resource_table.contains_id(id))
				{
					continue;
				}
				Resource resource = resource_table.get_resource_by_id(id);
				if (resource.compression_flag != 1)
				{
					throw new InvalidDataException($"T61: expected resource 0x{id:X16} to be CMPD-compressed");
				}
				reader.set_position(data_start + resource.original_offset);
				found[id] = reader.read((int)resource.original_size);
			}
		}
		List<ulong> missing = ids.Where(id => !found.ContainsKey(id)).ToList();
		if (missing.Count > 0)
		{
			throw new InvalidDataException("T61: source resources not found in the PAKs: " + string.Join(", ", missing.Select(id => "0x" + id.ToString("X16"))));
		}
		return found;
	}

	// --- CMPD container ------------------------------------------------------------------------------------------

	public sealed class CmpdBlock
	{
		public byte flag;

		public bool compressed;

		public byte[] data;
	}

	public static List<CmpdBlock> parse_cmpd(byte[] raw)
	{
		if (raw.Length < 8 || Encoding.ASCII.GetString(raw, 0, 4) != "CMPD")
		{
			throw new InvalidDataException("T61: resource is not a CMPD container");
		}
		int count = (int)read_u32(raw, 4);
		int header = 8;
		int position = header + count * 8;
		List<CmpdBlock> blocks = new List<CmpdBlock>();
		for (int i = 0; i < count; i++)
		{
			byte flag = raw[header + i * 8];
			int compressed_size = (raw[header + i * 8 + 1] << 16) | (raw[header + i * 8 + 2] << 8) | raw[header + i * 8 + 3];
			int uncompressed_size = (int)read_u32(raw, header + i * 8 + 4);
			byte[] payload = raw.Skip(position).Take(compressed_size).ToArray();
			if (payload.Length != compressed_size)
			{
				throw new InvalidDataException("T61: truncated CMPD block");
			}
			position += compressed_size;
			bool is_compressed = compressed_size < uncompressed_size;
			byte[] data = is_compressed ? Compression.decompress_mrea_block(payload) : payload;
			if (data.Length != uncompressed_size)
			{
				throw new InvalidDataException($"T61: CMPD block {i} decompressed to {data.Length} bytes, expected {uncompressed_size}");
			}
			blocks.Add(new CmpdBlock { flag = flag, compressed = is_compressed, data = data });
		}
		return blocks;
	}

	// Writes blocks with their original flags; a block that was stored raw stays raw (the TXTR header block).
	// compress: data -> LZO segments (Compression.compress_mrea_block in the patcher; injectable for tests).
	public static byte[] build_cmpd(List<CmpdBlock> blocks, Func<byte[], byte[]> compress)
	{
		List<byte[]> payloads = new List<byte[]>();
		List<byte> flags = new List<byte>();
		foreach (CmpdBlock block in blocks)
		{
			byte[] payload = block.data;
			byte flag = block.flag;
			if (block.compressed)
			{
				payload = compress(block.data);
				if (payload.Length >= block.data.Length)
				{
					// Did not shrink: store it raw (compressed size = uncompressed size), flagged like the raw TXTR
					// header blocks of the game's own resources.
					payload = block.data;
					flag = 0x00;
				}
			}
			if (payload.Length > 0xFFFFFF)
			{
				throw new InvalidDataException("T61: CMPD block too large");
			}
			payloads.Add(payload);
			flags.Add(flag);
		}
		List<byte> output = new List<byte>();
		output.AddRange(Encoding.ASCII.GetBytes("CMPD"));
		output.AddRange(Conversion.u32_to_4b((uint)blocks.Count));
		for (int i = 0; i < blocks.Count; i++)
		{
			int size = payloads[i].Length;
			output.Add(flags[i]);
			output.Add((byte)(size >> 16));
			output.Add((byte)(size >> 8));
			output.Add((byte)size);
			output.AddRange(Conversion.u32_to_4b((uint)blocks[i].data.Length));
		}
		foreach (byte[] payload in payloads)
		{
			output.AddRange(payload);
		}
		return BinaryHelper.pad_to_multiple(output.ToArray(), byte.MaxValue, 64u);
	}

	// Decompresses, applies the transform to the whole resource and packs it again with the same block layout.
	private static byte[] transform_compressed(byte[] raw, Func<byte[], byte[]> transform)
	{
		List<CmpdBlock> blocks = parse_cmpd(raw);
		byte[] whole = blocks.SelectMany(b => b.data).ToArray();
		byte[] changed = transform(whole);
		if (changed.Length != whole.Length)
		{
			throw new InvalidDataException("T61: transform must keep the resource size");
		}
		int offset = 0;
		foreach (CmpdBlock block in blocks)
		{
			block.data = changed.Skip(offset).Take(block.data.Length).ToArray();
			offset += block.data.Length;
		}
		return build_cmpd(blocks, Compression.compress_mrea_block);
	}

	// --- CMDL ------------------------------------------------------------------------------------------------------

	// Replaces every big-endian occurrence of each source ID. Each ID must occur at least once.
	public static byte[] replace_ids(byte[] data, Dictionary<ulong, ulong> id_map)
	{
		byte[] result = (byte[])data.Clone();
		foreach (KeyValuePair<ulong, ulong> pair in id_map)
		{
			byte[] needle = Conversion.u64_to_8b(pair.Key);
			byte[] replacement = Conversion.u64_to_8b(pair.Value);
			int hits = 0;
			for (int i = 0; i + 8 <= result.Length; i++)
			{
				if (result[i] == needle[0] && result.AsSpan(i, 8).SequenceEqual(needle))
				{
					Array.Copy(replacement, 0, result, i, 8);
					hits++;
					i += 7;
				}
			}
			if (hits == 0)
			{
				throw new InvalidDataException($"T61: texture ID 0x{pair.Key:X16} not found in the model");
			}
		}
		return result;
	}

	// --- CMPR recolor ----------------------------------------------------------------------------------------------

	// TXTR: format u32, width u16, height u16, mip count u32, then CMPR blocks of all mip levels up to the end.
	public static byte[] recolor_cmpr_texture(byte[] txtr, Palette look)
	{
		if (txtr.Length < 12 || read_u32(txtr, 0) != CMPR_FORMAT || (txtr.Length - 12) % 8 != 0)
		{
			throw new InvalidDataException("T61: texture is not a CMPR TXTR");
		}
		byte[] result = (byte[])txtr.Clone();
		for (int offset = 12; offset < result.Length; offset += 8)
		{
			recolor_block(result, offset, look);
		}
		return result;
	}

	public static void recolor_block(byte[] data, int offset, Palette look)
	{
		ushort c0 = (ushort)((data[offset] << 8) | data[offset + 1]);
		ushort c1 = (ushort)((data[offset + 2] << 8) | data[offset + 3]);
		uint indices = read_u32(data, offset + 4);
		bool four_colors = c0 > c1;
		ushort n0 = transform_565(c0, look);
		ushort n1 = transform_565(c1, look);
		if (four_colors)
		{
			if (n0 < n1)
			{
				(n0, n1) = (n1, n0);
				indices ^= 0x55555555u; // 0<->1, 2<->3
			}
			else if (n0 == n1)
			{
				// Equal endpoints switch the block to 3 colors + transparent (index 3). Every opaque entry is the
				// same color then, so point all texels at index 0: same look, no transparent texel, no tint.
				indices = 0u;
			}
		}
		else if (n0 > n1)
		{
			(n0, n1) = (n1, n0);
			indices = swap_indices_0_1(indices); // 2 = midpoint and 3 = transparent stay
		}
		data[offset] = (byte)(n0 >> 8);
		data[offset + 1] = (byte)n0;
		data[offset + 2] = (byte)(n1 >> 8);
		data[offset + 3] = (byte)n1;
		byte[] index_bytes = Conversion.u32_to_4b(indices);
		Array.Copy(index_bytes, 0, data, offset + 4, 4);
	}

	private static uint swap_indices_0_1(uint indices)
	{
		uint result = 0;
		for (int i = 0; i < 16; i++)
		{
			uint value = (indices >> (2 * i)) & 3u;
			if (value < 2)
			{
				value ^= 1u;
			}
			result |= value << (2 * i);
		}
		return result;
	}

	public static ushort transform_565(ushort color, Palette look)
	{
		(double r, double g, double b) = from_565(color);
		double or, og, ob;
		if (look.saturation <= 0.0)
		{
			double y = 0.299 * r + 0.587 * g + 0.114 * b;
			or = og = ob = y;
		}
		else
		{
			(double h, double l, double s) = rgb_to_hls(r, g, b);
			h = ((h + look.hue_degrees / 360.0) % 1.0 + 1.0) % 1.0;
			s = Math.Min(1.0, s * look.saturation);
			(or, og, ob) = hls_to_rgb(h, l, s);
		}
		return to_565(or * look.value, og * look.value, ob * look.value);
	}

	public static (double r, double g, double b) from_565(ushort color)
	{
		int r = (color >> 11) & 31;
		int g = (color >> 5) & 63;
		int b = color & 31;
		return (((r << 3) | (r >> 2)) / 255.0, ((g << 2) | (g >> 4)) / 255.0, ((b << 3) | (b >> 2)) / 255.0);
	}

	public static ushort to_565(double r, double g, double b)
	{
		int r5 = (int)Math.Round(Math.Clamp(r, 0.0, 1.0) * 31.0);
		int g6 = (int)Math.Round(Math.Clamp(g, 0.0, 1.0) * 63.0);
		int b5 = (int)Math.Round(Math.Clamp(b, 0.0, 1.0) * 31.0);
		return (ushort)((r5 << 11) | (g6 << 5) | b5);
	}

	// Same as Python's colorsys (the previews in the T61 doc were made with it).
	public static (double h, double l, double s) rgb_to_hls(double r, double g, double b)
	{
		double max = Math.Max(r, Math.Max(g, b));
		double min = Math.Min(r, Math.Min(g, b));
		double l = (min + max) / 2.0;
		if (max == min)
		{
			return (0.0, l, 0.0);
		}
		double s = l <= 0.5 ? (max - min) / (max + min) : (max - min) / (2.0 - max - min);
		double rc = (max - r) / (max - min);
		double gc = (max - g) / (max - min);
		double bc = (max - b) / (max - min);
		double h = r == max ? bc - gc : g == max ? 2.0 + rc - bc : 4.0 + gc - rc;
		h = (h / 6.0 % 1.0 + 1.0) % 1.0;
		return (h, l, s);
	}

	public static (double r, double g, double b) hls_to_rgb(double h, double l, double s)
	{
		if (s == 0.0)
		{
			return (l, l, l);
		}
		double m2 = l <= 0.5 ? l * (1.0 + s) : l + s - l * s;
		double m1 = 2.0 * l - m2;
		return (hls_value(m1, m2, h + 1.0 / 3.0), hls_value(m1, m2, h), hls_value(m1, m2, h - 1.0 / 3.0));
	}

	private static double hls_value(double m1, double m2, double hue)
	{
		hue = (hue % 1.0 + 1.0) % 1.0;
		if (hue < 1.0 / 6.0)
		{
			return m1 + (m2 - m1) * hue * 6.0;
		}
		if (hue < 0.5)
		{
			return m2;
		}
		if (hue < 2.0 / 3.0)
		{
			return m1 + (m2 - m1) * (2.0 / 3.0 - hue) * 6.0;
		}
		return m1;
	}

	private static uint read_u32(byte[] data, int offset)
	{
		return ((uint)data[offset] << 24) | ((uint)data[offset + 1] << 16) | ((uint)data[offset + 2] << 8) | data[offset + 3];
	}
}
